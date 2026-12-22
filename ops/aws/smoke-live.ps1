param([string]$Profile, [string]$Region = 'us-east-1')

$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$infrastructure = Join-Path $PSScriptRoot 'infrastructure'
$url = (terraform "-chdir=$infrastructure" output -raw url).TrimEnd('/')
$secret = terraform "-chdir=$infrastructure" output -raw runtime_secret_arn
$options = @('--region', $Region)
if ($Profile) { $options += @('--profile', $Profile) }

$plain = aws secretsmanager get-secret-value @options --secret-id $secret --query SecretString --output text | ConvertFrom-Json
$authorization = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes("operator:$($plain.operator)"))
$headers = @{ Authorization = "Basic $authorization"; Origin = $url }
try {
    $anonymous = Invoke-WebRequest "$url/live" -SkipHttpErrorCheck
    if ($anonymous.StatusCode -ne 401) { throw 'Dashboard authentication was not enforced.' }
    $settings = Invoke-RestMethod "$url/api/live/settings" -Headers $headers
    if ($settings.provider -ne 'bedrock') { throw 'Expected the Amazon Bedrock model provider.' }
    $request = @{question = 'Check ECS deployment health and recent ALB request and error metrics.' } | ConvertTo-Json
    $run = Invoke-RestMethod "$url/api/live/runs" -Method Post -Headers $headers -ContentType 'application/json' -Body $request -TimeoutSec 65
    if ($run.status -ne 'verified' -or $run.provider -ne 'bedrock' -or !$run.evidence.Count) {
        throw "The AWS investigation did not pass release verification. Run ID: $($run.id)."
    }
    $stored = Invoke-RestMethod "$url/api/live/runs/$($run.id)" -Headers $headers
    if ($stored.id -ne $run.id) { throw 'The AWS investigation could not be retrieved from the record store.' }
    $run | Select-Object id, target, status, model, elapsed_ms, input_tokens, output_tokens, repairs
}
finally {
    Remove-Variable plain,authorization,headers -ErrorAction SilentlyContinue
}
