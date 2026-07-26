#!/usr/bin/env python3
"""Create, inspect, update, or delete a SageMaker JumpStart endpoint.

Required environment variables:
  AWS_REGION
  SAGEMAKER_MODEL_ID
  SAGEMAKER_INSTANCE_TYPE
  SAGEMAKER_ENDPOINT_NAME
  SAGEMAKER_EXECUTION_ROLE_ARN   (deploy only)

Optional:
  SAGEMAKER_MODEL_VERSION        default: *
  SAGEMAKER_INITIAL_INSTANCE_COUNT default: 1
  GITHUB_SHA                     used for deterministic model names
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from typing import Any

import boto3
from botocore.exceptions import ClientError


def required_env(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise SystemExit(f"Missing required environment variable: {name}")
    return value


def settings(require_role: bool = False) -> dict[str, Any]:
    region = required_env("AWS_REGION")
    result: dict[str, Any] = {
        "region": region,
        "model_id": required_env("SAGEMAKER_MODEL_ID"),
        "model_version": os.getenv("SAGEMAKER_MODEL_VERSION", "*").strip() or "*",
        "instance_type": required_env("SAGEMAKER_INSTANCE_TYPE"),
        "endpoint_name": required_env("SAGEMAKER_ENDPOINT_NAME"),
        "instance_count": int(os.getenv("SAGEMAKER_INITIAL_INSTANCE_COUNT", "1")),
    }
    if result["instance_count"] < 1:
        raise SystemExit("SAGEMAKER_INITIAL_INSTANCE_COUNT must be at least 1")
    if require_role:
        result["execution_role_arn"] = required_env("SAGEMAKER_EXECUTION_ROLE_ARN")
    return result


def clients(region: str):
    return (
        boto3.client("sagemaker", region_name=region),
        boto3.client("service-quotas", region_name=region),
    )


def endpoint_description(sm, endpoint_name: str) -> dict[str, Any] | None:
    try:
        return sm.describe_endpoint(EndpointName=endpoint_name)
    except ClientError as exc:
        error = exc.response.get("Error", {})
        if error.get("Code") == "ValidationException" and "Could not find endpoint" in error.get(
            "Message", ""
        ):
            return None
        raise


def model_metadata(sm, model_id: str) -> dict[str, Any]:
    response = sm.describe_hub_content(
        HubName="SageMakerPublicHub",
        HubContentType="Model",
        HubContentName=model_id,
    )
    raw_document = response.get("HubContentDocument", "{}")
    return json.loads(raw_document) if isinstance(raw_document, str) else raw_document


def find_endpoint_quota(service_quotas, instance_type: str) -> dict[str, Any] | None:
    expected = f"{instance_type} for endpoint usage".lower()
    paginator = service_quotas.get_paginator("list_service_quotas")
    for page in paginator.paginate(ServiceCode="sagemaker"):
        for quota in page.get("Quotas", []):
            name = str(quota.get("QuotaName", "")).lower()
            if name == expected or (instance_type.lower() in name and "endpoint usage" in name):
                return quota
    return None


def preflight() -> None:
    cfg = settings(require_role=False)
    sm, sq = clients(cfg["region"])

    metadata = model_metadata(sm, cfg["model_id"])
    supported = metadata.get("SupportedInferenceInstanceTypes", [])
    default_instance = metadata.get("DefaultInferenceInstanceType")

    print(f"Model ID:          {cfg['model_id']}")
    print(f"Region:            {cfg['region']}")
    print(f"Requested instance:{cfg['instance_type']}")
    print(f"Default instance:  {default_instance or 'unknown'}")

    if supported and cfg["instance_type"] not in supported:
        preview = ", ".join(supported[:20])
        raise SystemExit(
            f"Instance {cfg['instance_type']} is not supported by {cfg['model_id']} in the "
            f"current JumpStart metadata. Supported examples: {preview}"
        )

    quota = find_endpoint_quota(sq, cfg["instance_type"])
    if quota is None:
        print(
            "WARNING: Could not locate the matching SageMaker endpoint quota. "
            "Deployment will still be attempted."
        )
    else:
        value = float(quota.get("Value", 0))
        print(f"Endpoint quota:    {value:g}")
        print(f"Quota code:        {quota.get('QuotaCode', 'unknown')}")
        if value < cfg["instance_count"]:
            raise SystemExit(
                f"Quota is {value:g}, but {cfg['instance_count']} instance(s) are requested. "
                "Request a quota increase in Service Quotas before deployment."
            )

    description = endpoint_description(sm, cfg["endpoint_name"])
    if description is None:
        print(f"Endpoint:          {cfg['endpoint_name']} (not created yet)")
    else:
        print(f"Endpoint:          {cfg['endpoint_name']} ({description['EndpointStatus']})")
        if description["EndpointStatus"] in {"Creating", "Updating", "SystemUpdating", "RollingBack"}:
            raise SystemExit("Endpoint is currently changing. Wait for it to finish before redeploying.")
        if description["EndpointStatus"] == "Failed":
            reason = description.get("FailureReason", "No failure reason returned")
            raise SystemExit(f"Existing endpoint is Failed: {reason}")


def safe_resource_name(prefix: str, suffix: str) -> str:
    value = re.sub(r"[^A-Za-z0-9-]", "-", f"{prefix}-{suffix}")
    value = re.sub(r"-+", "-", value).strip("-")
    return value[:63].rstrip("-")


def deploy() -> None:
    cfg = settings(require_role=True)
    preflight()

    # Import only for deploy so status/delete modes need only boto3.
    from sagemaker.core.jumpstart.configs import JumpStartConfig
    from sagemaker.serve.model_builder import ModelBuilder
    from sagemaker.train.configs import Compute

    sm, _ = clients(cfg["region"])
    existing = endpoint_description(sm, cfg["endpoint_name"])
    update_endpoint = existing is not None

    revision = os.getenv("GITHUB_SHA", str(int(time.time())))[:8]
    model_name = safe_resource_name(f"{cfg['endpoint_name']}-model", revision)

    print("Deploying JumpStart model")
    print(f"  model resource:  {model_name}")
    print(f"  endpoint:        {cfg['endpoint_name']}")
    print(f"  update existing: {update_endpoint}")

    compute = Compute(
        instance_type=cfg["instance_type"],
        instance_count=cfg["instance_count"],
    )
    jumpstart = JumpStartConfig(
        model_id=cfg["model_id"],
        model_version=cfg["model_version"],
        accept_eula=False,
    )
    builder = ModelBuilder.from_jumpstart_config(
        jumpstart_config=jumpstart,
        role_arn=cfg["execution_role_arn"],
        compute=compute,
    )

    builder.build(model_name=model_name)
    endpoint = builder.deploy(
        endpoint_name=cfg["endpoint_name"],
        update_endpoint=update_endpoint,
        wait=True,
        container_timeout_in_seconds=1800,
    )

    description = endpoint_description(sm, cfg["endpoint_name"])
    if not description or description.get("EndpointStatus") != "InService":
        raise SystemExit("Deployment returned without an InService endpoint")

    print(f"Endpoint is InService: {endpoint.endpoint_name}")
    print(f"Endpoint config: {description['EndpointConfigName']}")


def status() -> None:
    cfg = settings(require_role=False)
    sm, _ = clients(cfg["region"])
    description = endpoint_description(sm, cfg["endpoint_name"])
    if description is None:
        print(f"Endpoint does not exist: {cfg['endpoint_name']}")
        return

    output = {
        "EndpointName": description.get("EndpointName"),
        "EndpointStatus": description.get("EndpointStatus"),
        "EndpointConfigName": description.get("EndpointConfigName"),
        "CreationTime": str(description.get("CreationTime")),
        "LastModifiedTime": str(description.get("LastModifiedTime")),
        "FailureReason": description.get("FailureReason"),
    }
    print(json.dumps(output, indent=2, ensure_ascii=False))


def wait_until_deleted(sm, endpoint_name: str, timeout_seconds: int = 900) -> None:
    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        if endpoint_description(sm, endpoint_name) is None:
            return
        time.sleep(15)
    raise SystemExit(f"Timed out waiting for endpoint deletion: {endpoint_name}")


def delete() -> None:
    cfg = settings(require_role=False)
    sm, _ = clients(cfg["region"])
    description = endpoint_description(sm, cfg["endpoint_name"])

    active_config = None
    if description is not None:
        active_config = description.get("EndpointConfigName")
        status_value = description.get("EndpointStatus")
        if status_value in {"Creating", "Updating", "SystemUpdating", "RollingBack", "Deleting"}:
            raise SystemExit(
                f"Endpoint is currently {status_value}. Wait until the operation finishes before deleting."
            )
        print(f"Deleting endpoint: {cfg['endpoint_name']}")
        sm.delete_endpoint(EndpointName=cfg["endpoint_name"])
        wait_until_deleted(sm, cfg["endpoint_name"])
    else:
        print(f"Endpoint already absent: {cfg['endpoint_name']}")

    configs = sm.list_endpoint_configs(
        SortBy="CreationTime",
        SortOrder="Descending",
        NameContains=cfg["endpoint_name"],
        MaxResults=100,
    ).get("EndpointConfigs", [])
    for item in configs:
        name = item["EndpointConfigName"]
        try:
            sm.delete_endpoint_config(EndpointConfigName=name)
            print(f"Deleted endpoint config: {name}")
        except ClientError as exc:
            print(f"WARNING: Could not delete endpoint config {name}: {exc}", file=sys.stderr)

    models = sm.list_models(
        SortBy="CreationTime",
        SortOrder="Descending",
        NameContains=f"{cfg['endpoint_name']}-model",
        MaxResults=100,
    ).get("Models", [])
    for item in models:
        name = item["ModelName"]
        try:
            sm.delete_model(ModelName=name)
            print(f"Deleted model: {name}")
        except ClientError as exc:
            print(f"WARNING: Could not delete model {name}: {exc}", file=sys.stderr)

    if active_config and not configs:
        try:
            sm.delete_endpoint_config(EndpointConfigName=active_config)
            print(f"Deleted endpoint config: {active_config}")
        except ClientError:
            pass


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("preflight", "deploy", "status", "delete"))
    args = parser.parse_args()

    try:
        {
            "preflight": preflight,
            "deploy": deploy,
            "status": status,
            "delete": delete,
        }[args.action]()
    except ClientError as exc:
        error = exc.response.get("Error", {})
        print(
            f"AWS error {error.get('Code', 'Unknown')}: {error.get('Message', str(exc))}",
            file=sys.stderr,
        )
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
