#!/usr/bin/env bash
# Idempotently restore compute for an existing EKS cluster with a managed node group.
set -euo pipefail

AWS_REGION="${AWS_REGION:-ap-southeast-1}"
EKS_CLUSTER_NAME="${EKS_CLUSTER_NAME:-internship-prod}"
K8S_NAMESPACE="${K8S_NAMESPACE:-internship}"
NODEGROUP_NAME="${NODEGROUP_NAME:-app-ng}"
INSTANCE_TYPE="${INSTANCE_TYPE:-t3.medium}"
NODEGROUP_MIN_SIZE="${NODEGROUP_MIN_SIZE:-2}"
NODEGROUP_DESIRED_SIZE="${NODEGROUP_DESIRED_SIZE:-2}"
NODEGROUP_MAX_SIZE="${NODEGROUP_MAX_SIZE:-4}"
NODEGROUP_DISK_SIZE="${NODEGROUP_DISK_SIZE:-30}"
ALLOW_PUBLIC_NODEGROUP="${ALLOW_PUBLIC_NODEGROUP:-false}"
NODEGROUP_LT_NAME="${NODEGROUP_LT_NAME:-${EKS_CLUSTER_NAME}-${NODEGROUP_NAME}-lt}"

selected_subnets=()
cluster_subnets=()
cluster_vpc_id=""
target_nodegroup_role=""

require_command() {
  if ! command -v "$1" >/dev/null 2>&1; then
    echo "$1 is required." >&2
    exit 1
  fi
}

print_subnet_route() {
  local subnet_id="$1"
  local route_table_json
  route_table_json="$(aws ec2 describe-route-tables \
    --region "$AWS_REGION" \
    --filters "Name=association.subnet-id,Values=${subnet_id}" \
    --query 'RouteTables[0]' \
    --output json)"
  if [[ "$route_table_json" == "null" ]]; then
    route_table_json="$(aws ec2 describe-route-tables \
      --region "$AWS_REGION" \
      --filters "Name=vpc-id,Values=${cluster_vpc_id}" "Name=association.main,Values=true" \
      --query 'RouteTables[0]' \
      --output json)"
  fi

  jq -r --arg subnet "$subnet_id" '
    {
      subnet: $subnet,
      routeTableId: .RouteTableId,
      routes: [
        .Routes[]? | {
          destination: (.DestinationCidrBlock // .DestinationIpv6CidrBlock // ""),
          state: (.State // ""),
          gateway: (.GatewayId // .NatGatewayId // .TransitGatewayId // .VpcPeeringConnectionId // .NetworkInterfaceId // "")
        }
      ]
    }
  ' <<<"$route_table_json"
}

diagnostics() {
  echo "==> EKS nodegroup diagnostics" >&2
  aws eks describe-nodegroup \
    --region "$AWS_REGION" \
    --cluster-name "$EKS_CLUSTER_NAME" \
    --nodegroup-name "$NODEGROUP_NAME" \
    --query 'nodegroup.{status:status,health:health,resources:resources,nodeRole:nodeRole,subnets:subnets}' \
    --output json >&2 || true

  local asgs
  asgs="$(aws eks describe-nodegroup \
    --region "$AWS_REGION" \
    --cluster-name "$EKS_CLUSTER_NAME" \
    --nodegroup-name "$NODEGROUP_NAME" \
    --query 'nodegroup.resources.autoScalingGroups[].name' \
    --output text 2>/dev/null || true)"

  for asg in $asgs; do
    echo "==> Auto Scaling activities for ${asg}" >&2
    aws autoscaling describe-scaling-activities \
      --region "$AWS_REGION" \
      --auto-scaling-group-name "$asg" \
      --max-items 10 \
      --output table >&2 || true

    local instance_ids
    instance_ids="$(aws autoscaling describe-auto-scaling-groups \
      --region "$AWS_REGION" \
      --auto-scaling-group-names "$asg" \
      --query 'AutoScalingGroups[].Instances[].InstanceId' \
      --output text 2>/dev/null || true)"
    if [[ -n "$instance_ids" ]]; then
      echo "==> EC2 instance states for ${asg}" >&2
      read -r -a instance_id_array <<< "$instance_ids"
      aws ec2 describe-instances \
        --region "$AWS_REGION" \
        --instance-ids "${instance_id_array[@]}" \
        --query 'Reservations[].Instances[].{InstanceId:InstanceId,State:State.Name,SubnetId:SubnetId,PrivateIp:PrivateIpAddress,PublicIp:PublicIpAddress,LaunchTime:LaunchTime}' \
        --output table >&2 || true
    fi
  done

  if ((${#cluster_subnets[@]} > 0)); then
    echo "==> Subnet route diagnostics" >&2
    for subnet_id in "${cluster_subnets[@]}"; do
      print_subnet_route "$subnet_id" >&2 || true
    done
  fi

  kubectl get nodes -o wide >&2 || true
  kubectl get pods -n kube-system -o wide >&2 || true
}

trap 'status=$?; if [[ $status -ne 0 ]]; then diagnostics; fi' EXIT

require_command aws
require_command jq
require_command kubectl

if [[ "$ALLOW_PUBLIC_NODEGROUP" != "true" && "$ALLOW_PUBLIC_NODEGROUP" != "false" ]]; then
  echo "ALLOW_PUBLIC_NODEGROUP must be true or false." >&2
  exit 1
fi

cluster_json="$(aws eks describe-cluster \
  --region "$AWS_REGION" \
  --name "$EKS_CLUSTER_NAME" \
  --output json)"

cluster_status="$(jq -r '.cluster.status' <<<"$cluster_json")"
if [[ "$cluster_status" != "ACTIVE" ]]; then
  echo "EKS cluster ${EKS_CLUSTER_NAME} exists but is not ACTIVE. Current status: ${cluster_status}" >&2
  exit 1
fi

cluster_vpc_id="$(jq -r '.cluster.resourcesVpcConfig.vpcId' <<<"$cluster_json")"
mapfile -t cluster_subnets < <(jq -r '.cluster.resourcesVpcConfig.subnetIds[]' <<<"$cluster_json")

aws eks update-kubeconfig \
  --region "$AWS_REGION" \
  --name "$EKS_CLUSTER_NAME"

ready_nodes="$(kubectl get nodes --no-headers 2>/dev/null | awk '$2 ~ /(^|,)Ready(,|$)/ { count++ } END { print count + 0 }' || true)"
if [[ "${ready_nodes:-0}" -gt 0 ]]; then
  echo "==> Cluster already has ${ready_nodes} Ready node(s); no node group will be created."
  if [[ -n "${GITHUB_OUTPUT:-}" ]]; then
    {
      echo "NODEGROUP_STATUS=ready-nodes-present"
      echo "READY_NODE_COUNT=${ready_nodes}"
    } >> "$GITHUB_OUTPUT"
  fi
  exit 0
fi

mapfile -t existing_nodegroups < <(aws eks list-nodegroups \
  --region "$AWS_REGION" \
  --cluster-name "$EKS_CLUSTER_NAME" \
  --query 'nodegroups[]' \
  --output text | tr '\t' '\n' | sed '/^$/d')

for nodegroup in "${existing_nodegroups[@]}"; do
  nodegroup_json="$(aws eks describe-nodegroup \
    --region "$AWS_REGION" \
    --cluster-name "$EKS_CLUSTER_NAME" \
    --nodegroup-name "$nodegroup" \
    --output json)"
  status="$(jq -r '.nodegroup.status' <<<"$nodegroup_json")"
  if [[ "$status" == "ACTIVE" ]]; then
    echo "==> Managed node group ${nodegroup} is already ACTIVE; no duplicate node group will be created."
    kubectl wait --for=condition=Ready nodes --all --timeout=600s
    ready_nodes="$(kubectl get nodes --no-headers | awk '$2 ~ /(^|,)Ready(,|$)/ { count++ } END { print count + 0 }')"
    if [[ -n "${GITHUB_OUTPUT:-}" ]]; then
      {
        echo "NODEGROUP_STATUS=active-existing"
        echo "READY_NODE_COUNT=${ready_nodes}"
      } >> "$GITHUB_OUTPUT"
    fi
    exit 0
  fi
done

target_nodegroup_json="$(aws eks describe-nodegroup \
  --region "$AWS_REGION" \
  --cluster-name "$EKS_CLUSTER_NAME" \
  --nodegroup-name "$NODEGROUP_NAME" \
  --output json 2>/dev/null || true)"

if [[ -n "$target_nodegroup_json" ]]; then
  target_status="$(jq -r '.nodegroup.status' <<<"$target_nodegroup_json")"
  target_nodegroup_role="$(jq -r '.nodegroup.nodeRole // empty' <<<"$target_nodegroup_json")"
  if [[ "$target_status" == "CREATE_FAILED" ]]; then
    echo "==> Existing node group ${NODEGROUP_NAME} is CREATE_FAILED. Health issues:"
    jq '.nodegroup.health.issues // []' <<<"$target_nodegroup_json"
    echo "==> Deleting failed node group ${NODEGROUP_NAME} so it can be recreated with the same name."
    aws eks delete-nodegroup \
      --region "$AWS_REGION" \
      --cluster-name "$EKS_CLUSTER_NAME" \
      --nodegroup-name "$NODEGROUP_NAME" \
      >/dev/null
    aws eks wait nodegroup-deleted \
      --region "$AWS_REGION" \
      --cluster-name "$EKS_CLUSTER_NAME" \
      --nodegroup-name "$NODEGROUP_NAME"
  elif [[ "$target_status" != "DELETING" ]]; then
    echo "Node group ${NODEGROUP_NAME} exists in status ${target_status}; refusing to create a duplicate." >&2
    exit 1
  fi
fi

classify_subnets() {
  local subnet_json
  subnet_json="$(aws ec2 describe-subnets \
    --region "$AWS_REGION" \
    --subnet-ids "${cluster_subnets[@]}" \
    --output json)"

  private_nat_subnets=()
  public_subnets=()

  for subnet_id in "${cluster_subnets[@]}"; do
    local map_public available_ip az route_table_json has_nat has_igw
    map_public="$(jq -r --arg id "$subnet_id" '.Subnets[] | select(.SubnetId == $id) | .MapPublicIpOnLaunch' <<<"$subnet_json")"
    available_ip="$(jq -r --arg id "$subnet_id" '.Subnets[] | select(.SubnetId == $id) | .AvailableIpAddressCount' <<<"$subnet_json")"
    az="$(jq -r --arg id "$subnet_id" '.Subnets[] | select(.SubnetId == $id) | .AvailabilityZone' <<<"$subnet_json")"
    route_table_json="$(aws ec2 describe-route-tables \
      --region "$AWS_REGION" \
      --filters "Name=association.subnet-id,Values=${subnet_id}" \
      --query 'RouteTables[0]' \
      --output json)"
    if [[ "$route_table_json" == "null" ]]; then
      route_table_json="$(aws ec2 describe-route-tables \
        --region "$AWS_REGION" \
        --filters "Name=vpc-id,Values=${cluster_vpc_id}" "Name=association.main,Values=true" \
        --query 'RouteTables[0]' \
        --output json)"
    fi

    has_nat="$(jq -r '[.Routes[]? | select((.DestinationCidrBlock == "0.0.0.0/0" or .DestinationIpv6CidrBlock == "::/0") and ((.NatGatewayId // "") | startswith("nat-")) and ((.State // "active") == "active"))] | length' <<<"$route_table_json")"
    has_igw="$(jq -r '[.Routes[]? | select((.DestinationCidrBlock == "0.0.0.0/0" or .DestinationIpv6CidrBlock == "::/0") and ((.GatewayId // "") | startswith("igw-")) and ((.State // "active") == "active"))] | length' <<<"$route_table_json")"

    echo "==> Subnet ${subnet_id} (${az}) availableIp=${available_ip} mapPublicIp=${map_public} natRoutes=${has_nat} igwRoutes=${has_igw}"

    if [[ "$available_ip" -lt 6 ]]; then
      echo "    Skipping ${subnet_id}: fewer than 6 available IP addresses."
      continue
    fi

    if [[ "$has_nat" -gt 0 ]]; then
      private_nat_subnets+=("$subnet_id")
    elif [[ "$has_igw" -gt 0 && "$map_public" == "true" ]]; then
      public_subnets+=("$subnet_id")
    fi
  done

  if ((${#private_nat_subnets[@]} > 0)); then
    selected_subnets=("${private_nat_subnets[@]}")
    echo "==> Selected private subnet(s) with NAT: ${selected_subnets[*]}"
    return
  fi

  if [[ "$ALLOW_PUBLIC_NODEGROUP" == "true" && ${#public_subnets[@]} -gt 0 ]]; then
    selected_subnets=("${public_subnets[@]}")
    echo "==> Selected public subnet(s) because ALLOW_PUBLIC_NODEGROUP=true: ${selected_subnets[*]}"
    return
  fi

  echo "No private subnet with NAT route was found." >&2
  echo "Set ALLOW_PUBLIC_NODEGROUP=true to use public subnets that have MapPublicIpOnLaunch=true, or add outbound routing outside this script." >&2
  exit 1
}

resolve_node_role() {
  if [[ -n "${EKS_NODE_ROLE_ARN:-}" ]]; then
    printf '%s\n' "$EKS_NODE_ROLE_ARN"
    return
  fi

  if [[ -n "$target_nodegroup_role" ]]; then
    printf '%s\n' "$target_nodegroup_role"
    return
  fi

  local role_name
  for role_name in \
    "${EKS_CLUSTER_NAME}-node" \
    "${EKS_CLUSTER_NAME}-node-role" \
    "internship-eks-node" \
    "internship-prod-node" \
    "AmazonEKSNodeRole"; do
    local arn
    arn="$(aws iam get-role --role-name "$role_name" --query 'Role.Arn' --output text 2>/dev/null || true)"
    if [[ -n "$arn" && "$arn" != "None" ]]; then
      printf '%s\n' "$arn"
      return
    fi
  done

  echo "Unable to determine EKS node IAM role. Set EKS_NODE_ROLE_ARN to an EC2 node role, not the IRSA runtime role." >&2
  exit 1
}

attach_policy_if_missing() {
  local role_name="$1"
  local policy_arn="$2"
  local attached
  attached="$(aws iam list-attached-role-policies \
    --role-name "$role_name" \
    --query "AttachedPolicies[?PolicyArn=='${policy_arn}'] | length(@)" \
    --output text)"
  if [[ "$attached" == "0" ]]; then
    echo "==> Attaching ${policy_arn} to ${role_name}"
    aws iam attach-role-policy \
      --role-name "$role_name" \
      --policy-arn "$policy_arn"
  else
    echo "==> ${role_name} already has ${policy_arn}"
  fi
}

ensure_node_role_policies() {
  local role_arn="$1"
  local role_name="${role_arn##*/}"
  local ecr_policy="arn:aws:iam::aws:policy/AmazonEC2ContainerRegistryPullOnly"
  if ! aws iam get-policy --policy-arn "$ecr_policy" >/dev/null 2>&1; then
    ecr_policy="arn:aws:iam::aws:policy/AmazonEC2ContainerRegistryReadOnly"
  fi

  attach_policy_if_missing "$role_name" "arn:aws:iam::aws:policy/AmazonEKSWorkerNodePolicy"
  attach_policy_if_missing "$role_name" "$ecr_policy"

  local cni_role
  cni_role="$(aws eks describe-addon \
    --region "$AWS_REGION" \
    --cluster-name "$EKS_CLUSTER_NAME" \
    --addon-name vpc-cni \
    --query 'addon.serviceAccountRoleArn' \
    --output text 2>/dev/null || true)"
  if [[ -n "$cni_role" && "$cni_role" != "None" ]]; then
    echo "==> VPC CNI has its own IRSA role; skipping AmazonEKS_CNI_Policy on node role."
  else
    attach_policy_if_missing "$role_name" "arn:aws:iam::aws:policy/AmazonEKS_CNI_Policy"
  fi
}

ensure_launch_template() {
  local lt_data lt_id lt_version
  lt_data="$(mktemp)"
  jq -n --argjson disk "$NODEGROUP_DISK_SIZE" '{
    BlockDeviceMappings: [
      {
        DeviceName: "/dev/xvda",
        Ebs: {
          VolumeSize: $disk,
          VolumeType: "gp3",
          DeleteOnTermination: true,
          Encrypted: true
        }
      }
    ],
    MetadataOptions: {
      HttpTokens: "required",
      HttpPutResponseHopLimit: 2
    }
  }' > "$lt_data"

  lt_id="$(aws ec2 describe-launch-templates \
    --region "$AWS_REGION" \
    --launch-template-names "$NODEGROUP_LT_NAME" \
    --query 'LaunchTemplates[0].LaunchTemplateId' \
    --output text 2>/dev/null || true)"

  if [[ -z "$lt_id" || "$lt_id" == "None" ]]; then
    echo "==> Creating launch template ${NODEGROUP_LT_NAME} with gp3 ${NODEGROUP_DISK_SIZE} GiB root volume" >&2
    lt_json="$(aws ec2 create-launch-template \
      --region "$AWS_REGION" \
      --launch-template-name "$NODEGROUP_LT_NAME" \
      --launch-template-data "file://${lt_data}")"
    lt_version="$(jq -r '.LaunchTemplate.LatestVersionNumber' <<<"$lt_json")"
  else
    echo "==> Creating new launch template version for ${NODEGROUP_LT_NAME}" >&2
    latest_version="\$Latest"
    lt_json="$(aws ec2 create-launch-template-version \
      --region "$AWS_REGION" \
      --launch-template-name "$NODEGROUP_LT_NAME" \
      --source-version "$latest_version" \
      --launch-template-data "file://${lt_data}")"
    lt_version="$(jq -r '.LaunchTemplateVersion.VersionNumber' <<<"$lt_json")"
  fi

  rm -f "$lt_data"
  printf '%s\n' "$lt_version"
}

classify_subnets
node_role_arn="$(resolve_node_role)"
ensure_node_role_policies "$node_role_arn"
launch_template_version="$(ensure_launch_template)"

echo "==> Creating managed node group ${NODEGROUP_NAME}"
aws eks create-nodegroup \
  --region "$AWS_REGION" \
  --cluster-name "$EKS_CLUSTER_NAME" \
  --nodegroup-name "$NODEGROUP_NAME" \
  --subnets "${selected_subnets[@]}" \
  --node-role "$node_role_arn" \
  --scaling-config "minSize=${NODEGROUP_MIN_SIZE},desiredSize=${NODEGROUP_DESIRED_SIZE},maxSize=${NODEGROUP_MAX_SIZE}" \
  --instance-types "$INSTANCE_TYPE" \
  --capacity-type ON_DEMAND \
  --launch-template "name=${NODEGROUP_LT_NAME},version=${launch_template_version}" \
  --tags "Project=internship,Environment=production,ManagedBy=github-actions" \
  >/dev/null

echo "==> Waiting for node group ${NODEGROUP_NAME} to become ACTIVE"
aws eks wait nodegroup-active \
  --region "$AWS_REGION" \
  --cluster-name "$EKS_CLUSTER_NAME" \
  --nodegroup-name "$NODEGROUP_NAME"

aws eks update-kubeconfig \
  --region "$AWS_REGION" \
  --name "$EKS_CLUSTER_NAME"

echo "==> Waiting for Kubernetes nodes to become Ready"
kubectl wait --for=condition=Ready nodes --all --timeout=600s
ready_nodes="$(kubectl get nodes --no-headers | awk '$2 ~ /(^|,)Ready(,|$)/ { count++ } END { print count + 0 }')"

kubectl get nodes -o wide
kubectl get daemonset aws-node kube-proxy -n kube-system
kubectl rollout status deployment/coredns -n kube-system --timeout=300s

if [[ -n "${GITHUB_OUTPUT:-}" ]]; then
  {
    echo "NODEGROUP_STATUS=active-created"
    echo "READY_NODE_COUNT=${ready_nodes}"
  } >> "$GITHUB_OUTPUT"
fi
