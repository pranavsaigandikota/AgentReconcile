FROM python:3.12.12-slim
WORKDIR /app
COPY pyproject.toml requirements-incident.txt ./
COPY agentreconcile ./agentreconcile
COPY korson ./korson
RUN pip install --no-cache-dir -r requirements-incident.txt .
ADD --chmod=0444 --checksum=sha256:90a6f1a7978a1b1b096dca6c57511ca48d3b8cf052f8e704baf358f34ea2f21b https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem /app/rds-ca.pem
USER 10001:10001
EXPOSE 8090
CMD ["python","-m","uvicorn","agentreconcile.incident_api:app","--host","0.0.0.0","--port","8090"]
