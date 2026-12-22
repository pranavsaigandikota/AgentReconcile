FROM maven:3.9.11-eclipse-temurin-21 AS build
WORKDIR /src
COPY pom.xml .
RUN mvn -B dependency:go-offline
COPY src src
RUN mvn -B package

FROM eclipse-temurin:21-jre-jammy
WORKDIR /app
COPY --from=build /src/target/engine-0.1.0.jar engine.jar
ADD --chmod=0444 --checksum=sha256:90a6f1a7978a1b1b096dca6c57511ca48d3b8cf052f8e704baf358f34ea2f21b https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem /app/rds-ca.pem
RUN mkdir -p /app/runs && chown -R 10001:10001 /app
USER 10001:10001
ENV AR_BIND=0.0.0.0 AR_RUN_DIR=/app/runs
EXPOSE 8080
ENTRYPOINT ["java","-jar","engine.jar"]
