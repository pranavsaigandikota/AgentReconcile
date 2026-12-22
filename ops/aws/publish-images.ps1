param(
    [Parameter(Mandatory)] [ValidatePattern('^[A-Za-z0-9][A-Za-z0-9_.-]{1,99}$')] [string]$Release,
    [string]$Profile,
    [string]$Region = 'us-east-1'
)

$ErrorActionPreference = 'Stop'
$previousNativeErrorPreference = $PSNativeCommandUseErrorActionPreference
$PSNativeCommandUseErrorActionPreference = $true
$projectPath = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
$bootstrap = Join-Path $PSScriptRoot 'bootstrap'
$infrastructure = Join-Path $PSScriptRoot 'infrastructure'
$awsOptions = @('--region', $Region)
if ($Profile) { $awsOptions += @('--profile', $Profile) }

try {
    $repositories = terraform "-chdir=$bootstrap" output -json repositories | ConvertFrom-Json
    $registry = ($repositories.engine -split '/')[0]
    $account = (aws sts get-caller-identity @awsOptions --output text --query Account).Trim()
    if (!$registry.StartsWith("$account.dkr.ecr.$Region.")) {
        throw 'The authenticated account and region do not match the Terraform repositories.'
    }
    aws ecr get-login-password @awsOptions | docker login --username AWS --password-stdin $registry
    $images = [ordered]@{}
    foreach ($name in @('engine', 'agent', 'dashboard')) {
        $context = if ($name -eq 'agent') { Join-Path $projectPath 'sdk' } else { Join-Path $projectPath $name }
        $repository = $repositories.$name
        $repositoryName = $repository.Substring($registry.Length + 1)
        $imageTag = "${repository}:$Release"
        $digest = (aws ecr batch-get-image @awsOptions --repository-name $repositoryName --image-ids "imageTag=$Release" --output text --query 'images[0].imageId.imageDigest').Trim()
        if ($digest -eq 'None') {
            docker buildx build --platform linux/amd64 --push --tag $imageTag $context
            $digest = (aws ecr describe-images @awsOptions --repository-name $repositoryName --image-ids "imageTag=$Release" --output text --query 'imageDetails[0].imageDigest').Trim()
        }
        if ($digest -notmatch '^sha256:[a-f0-9]{64}$') { throw "ECR did not return an image digest for $name." }
        $images[$name] = "${repository}@$digest"
    }
    @{ images = $images; region = $Region } | ConvertTo-Json -Depth 5 |
        Set-Content -Encoding utf8 -LiteralPath (Join-Path $infrastructure 'release.auto.tfvars.json')
    Write-Output 'Published three images. Terraform image digests are in release.auto.tfvars.json.'
}
finally {
    $PSNativeCommandUseErrorActionPreference = $previousNativeErrorPreference
}
