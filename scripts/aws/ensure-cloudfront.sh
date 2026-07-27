#!/usr/bin/env bash
# Validate or create a CloudFront distribution for private S3 frontend + ALB API/chat origins.
set -euo pipefail

AWS_REGION="${AWS_REGION:-ap-southeast-1}"
AWS_ACCOUNT_ID="${AWS_ACCOUNT_ID:-}"
FRONTEND_BUCKET="${FRONTEND_BUCKET:-internship-prod-frontend-587953673860}"
CLOUDFRONT_DISTRIBUTION_ID="${CLOUDFRONT_DISTRIBUTION_ID:-}"
CREATE_CLOUDFRONT="${CREATE_CLOUDFRONT:-false}"
ALB_DNS="${ALB_DNS:-}"
OAC_NAME="${OAC_NAME:-${FRONTEND_BUCKET}-oac}"
DISTRIBUTION_COMMENT="${DISTRIBUTION_COMMENT:-Internship production CloudFront ${FRONTEND_BUCKET}}"

require_command() {
  if ! command -v "$1" >/dev/null 2>&1; then
    echo "$1 is required." >&2
    exit 1
  fi
}

emit_outputs() {
  local distribution_id="$1"
  local domain="$2"
  if [[ -n "${GITHUB_OUTPUT:-}" ]]; then
    {
      echo "CLOUDFRONT_DISTRIBUTION_ID=${distribution_id}"
      echo "CLOUDFRONT_DOMAIN=${domain}"
    } >> "$GITHUB_OUTPUT"
  fi
  if [[ -n "${GITHUB_STEP_SUMMARY:-}" ]]; then
    {
      echo
      echo "CloudFront distribution: ${distribution_id}"
      echo "CloudFront domain: https://${domain}"
    } >> "$GITHUB_STEP_SUMMARY"
  fi
}

ensure_private_bucket() {
  echo "==> Ensuring ${FRONTEND_BUCKET} blocks public access"
  aws s3api put-public-access-block \
    --bucket "$FRONTEND_BUCKET" \
    --public-access-block-configuration \
      BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true

  aws s3api delete-bucket-website --bucket "$FRONTEND_BUCKET" >/dev/null 2>&1 || true
}

ensure_oac() {
  local oac_id
  oac_id="$(aws cloudfront list-origin-access-controls \
    --query "OriginAccessControlList.Items[?Name=='${OAC_NAME}'].Id | [0]" \
    --output text 2>/dev/null || true)"

  if [[ -n "$oac_id" && "$oac_id" != "None" ]]; then
    printf '%s\n' "$oac_id"
    return
  fi

  local config_file
  config_file="$(mktemp)"
  jq -n --arg name "$OAC_NAME" '{
    Name: $name,
    Description: "OAC for private internship frontend bucket",
    SigningProtocol: "sigv4",
    SigningBehavior: "always",
    OriginAccessControlOriginType: "s3"
  }' > "$config_file"

  echo "==> Creating CloudFront Origin Access Control ${OAC_NAME}" >&2
  oac_id="$(aws cloudfront create-origin-access-control \
    --origin-access-control-config "file://${config_file}" \
    --query 'OriginAccessControl.Id' \
    --output text)"
  rm -f "$config_file"
  printf '%s\n' "$oac_id"
}

find_distribution_by_comment() {
  aws cloudfront list-distributions \
    --query "DistributionList.Items[?Comment=='${DISTRIBUTION_COMMENT}'] | [0].{Id:Id,DomainName:DomainName,Status:Status}" \
    --output json 2>/dev/null || true
}

create_distribution_config() {
  local oac_id="$1"
  local config_file="$2"
  local s3_domain="${FRONTEND_BUCKET}.s3.${AWS_REGION}.amazonaws.com"
  local caller_reference="${CLOUDFRONT_CALLER_REFERENCE:-internship-${FRONTEND_BUCKET}}"

  jq -n \
    --arg caller "$caller_reference" \
    --arg comment "$DISTRIBUTION_COMMENT" \
    --arg s3Origin "frontend-s3" \
    --arg s3Domain "$s3_domain" \
    --arg oacId "$oac_id" \
    --arg albOrigin "application-alb" \
    --arg albDomain "$ALB_DNS" \
    '{
      CallerReference: $caller,
      Comment: $comment,
      Enabled: true,
      IsIPV6Enabled: true,
      HttpVersion: "http2and3",
      DefaultRootObject: "index.html",
      PriceClass: "PriceClass_100",
      Aliases: { Quantity: 0 },
      Origins: {
        Quantity: 2,
        Items: [
          {
            Id: $s3Origin,
            DomainName: $s3Domain,
            OriginPath: "",
            S3OriginConfig: { OriginAccessIdentity: "" },
            OriginAccessControlId: $oacId,
            ConnectionAttempts: 3,
            ConnectionTimeout: 10
          },
          {
            Id: $albOrigin,
            DomainName: $albDomain,
            OriginPath: "",
            CustomHeaders: { Quantity: 0 },
            CustomOriginConfig: {
              HTTPPort: 80,
              HTTPSPort: 443,
              OriginProtocolPolicy: "http-only",
              OriginSslProtocols: { Quantity: 1, Items: ["TLSv1.2"] },
              OriginReadTimeout: 60,
              OriginKeepaliveTimeout: 5
            },
            ConnectionAttempts: 3,
            ConnectionTimeout: 10
          }
        ]
      },
      OriginGroups: { Quantity: 0 },
      DefaultCacheBehavior: {
        TargetOriginId: $s3Origin,
        ViewerProtocolPolicy: "redirect-to-https",
        AllowedMethods: {
          Quantity: 3,
          Items: ["GET", "HEAD", "OPTIONS"],
          CachedMethods: { Quantity: 3, Items: ["GET", "HEAD", "OPTIONS"] }
        },
        Compress: true,
        ForwardedValues: {
          QueryString: false,
          Cookies: { Forward: "none" },
          Headers: { Quantity: 0 }
        },
        TrustedSigners: { Enabled: false, Quantity: 0 },
        MinTTL: 0,
        DefaultTTL: 86400,
        MaxTTL: 31536000,
        LambdaFunctionAssociations: { Quantity: 0 },
        FunctionAssociations: { Quantity: 0 },
        FieldLevelEncryptionId: "",
        SmoothStreaming: false
      },
      CacheBehaviors: {
        Quantity: 3,
        Items: [
          {
            PathPattern: "/api/*",
            TargetOriginId: $albOrigin,
            ViewerProtocolPolicy: "redirect-to-https",
            AllowedMethods: {
              Quantity: 7,
              Items: ["GET", "HEAD", "OPTIONS", "PUT", "POST", "PATCH", "DELETE"],
              CachedMethods: { Quantity: 3, Items: ["GET", "HEAD", "OPTIONS"] }
            },
            Compress: true,
            ForwardedValues: {
              QueryString: true,
              Cookies: { Forward: "all" },
              Headers: { Quantity: 1, Items: ["*"] }
            },
            TrustedSigners: { Enabled: false, Quantity: 0 },
            MinTTL: 0,
            DefaultTTL: 0,
            MaxTTL: 0,
            LambdaFunctionAssociations: { Quantity: 0 },
            FunctionAssociations: { Quantity: 0 },
            FieldLevelEncryptionId: "",
            SmoothStreaming: false
          },
          {
            PathPattern: "/chat/*",
            TargetOriginId: $albOrigin,
            ViewerProtocolPolicy: "redirect-to-https",
            AllowedMethods: {
              Quantity: 7,
              Items: ["GET", "HEAD", "OPTIONS", "PUT", "POST", "PATCH", "DELETE"],
              CachedMethods: { Quantity: 3, Items: ["GET", "HEAD", "OPTIONS"] }
            },
            Compress: true,
            ForwardedValues: {
              QueryString: true,
              Cookies: { Forward: "all" },
              Headers: { Quantity: 1, Items: ["*"] }
            },
            TrustedSigners: { Enabled: false, Quantity: 0 },
            MinTTL: 0,
            DefaultTTL: 0,
            MaxTTL: 0,
            LambdaFunctionAssociations: { Quantity: 0 },
            FunctionAssociations: { Quantity: 0 },
            FieldLevelEncryptionId: "",
            SmoothStreaming: false
          },
          {
            PathPattern: "/socket.io/*",
            TargetOriginId: $albOrigin,
            ViewerProtocolPolicy: "redirect-to-https",
            AllowedMethods: {
              Quantity: 7,
              Items: ["GET", "HEAD", "OPTIONS", "PUT", "POST", "PATCH", "DELETE"],
              CachedMethods: { Quantity: 3, Items: ["GET", "HEAD", "OPTIONS"] }
            },
            Compress: false,
            ForwardedValues: {
              QueryString: true,
              Cookies: { Forward: "all" },
              Headers: { Quantity: 1, Items: ["*"] }
            },
            TrustedSigners: { Enabled: false, Quantity: 0 },
            MinTTL: 0,
            DefaultTTL: 0,
            MaxTTL: 0,
            LambdaFunctionAssociations: { Quantity: 0 },
            FunctionAssociations: { Quantity: 0 },
            FieldLevelEncryptionId: "",
            SmoothStreaming: false
          }
        ]
      },
      CustomErrorResponses: {
        Quantity: 2,
        Items: [
          { ErrorCode: 403, ResponsePagePath: "/index.html", ResponseCode: "200", ErrorCachingMinTTL: 0 },
          { ErrorCode: 404, ResponsePagePath: "/index.html", ResponseCode: "200", ErrorCachingMinTTL: 0 }
        ]
      },
      Logging: { Enabled: false, IncludeCookies: false, Bucket: "", Prefix: "" },
      ViewerCertificate: { CloudFrontDefaultCertificate: true },
      Restrictions: { GeoRestriction: { RestrictionType: "none", Quantity: 0 } },
      WebACLId: ""
    }' > "$config_file"
}

ensure_bucket_policy() {
  local distribution_id="$1"
  local policy_file
  local source_arn="arn:aws:cloudfront::${AWS_ACCOUNT_ID}:distribution/${distribution_id}"
  local sid="AllowCloudFrontRead${distribution_id}"
  policy_file="$(mktemp)"

  if ! aws s3api get-bucket-policy \
    --bucket "$FRONTEND_BUCKET" \
    --query Policy \
    --output text > "$policy_file" 2>/dev/null; then
    printf '{"Version":"2012-10-17","Statement":[]}\n' > "$policy_file"
  fi

  jq \
    --arg sid "$sid" \
    --arg bucket "$FRONTEND_BUCKET" \
    --arg sourceArn "$source_arn" \
    '
      .Version = (.Version // "2012-10-17")
      | .Statement = ((.Statement // []) | map(select(.Sid != $sid)) + [
          {
            Sid: $sid,
            Effect: "Allow",
            Principal: { Service: "cloudfront.amazonaws.com" },
            Action: "s3:GetObject",
            Resource: "arn:aws:s3:::\($bucket)/*",
            Condition: {
              StringEquals: {
                "AWS:SourceArn": $sourceArn
              }
            }
          }
        ])
    ' "$policy_file" > "${policy_file}.next"

  aws s3api put-bucket-policy \
    --bucket "$FRONTEND_BUCKET" \
    --policy "file://${policy_file}.next"

  rm -f "$policy_file" "${policy_file}.next"
}

require_command aws
require_command jq

if [[ "$CREATE_CLOUDFRONT" != "true" && "$CREATE_CLOUDFRONT" != "false" ]]; then
  echo "CREATE_CLOUDFRONT must be true or false." >&2
  exit 1
fi

if [[ -z "$AWS_ACCOUNT_ID" ]]; then
  AWS_ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text)"
fi

ensure_private_bucket

if [[ -n "$CLOUDFRONT_DISTRIBUTION_ID" ]]; then
  echo "==> Validating CloudFront distribution ${CLOUDFRONT_DISTRIBUTION_ID}"
  distribution_json="$(aws cloudfront get-distribution --id "$CLOUDFRONT_DISTRIBUTION_ID")"
  cloudfront_domain="$(jq -r '.Distribution.DomainName' <<<"$distribution_json")"
  status="$(jq -r '.Distribution.Status' <<<"$distribution_json")"
  if [[ "$status" != "Deployed" ]]; then
    aws cloudfront wait distribution-deployed --id "$CLOUDFRONT_DISTRIBUTION_ID"
  fi
  ensure_bucket_policy "$CLOUDFRONT_DISTRIBUTION_ID"
  emit_outputs "$CLOUDFRONT_DISTRIBUTION_ID" "$cloudfront_domain"
  exit 0
fi

existing_distribution="$(find_distribution_by_comment)"
existing_id="$(jq -r '.Id // empty' <<<"$existing_distribution")"
if [[ -n "$existing_id" ]]; then
  cloudfront_domain="$(jq -r '.DomainName' <<<"$existing_distribution")"
  status="$(jq -r '.Status' <<<"$existing_distribution")"
  echo "==> Found existing distribution ${existing_id} (${status}) for ${FRONTEND_BUCKET}"
  if [[ "$status" != "Deployed" ]]; then
    aws cloudfront wait distribution-deployed --id "$existing_id"
  fi
  ensure_bucket_policy "$existing_id"
  emit_outputs "$existing_id" "$cloudfront_domain"
  exit 0
fi

if [[ "$CREATE_CLOUDFRONT" != "true" ]]; then
  echo "CLOUDFRONT_DISTRIBUTION_ID is required unless CREATE_CLOUDFRONT=true." >&2
  exit 1
fi

if [[ -z "$ALB_DNS" ]]; then
  echo "ALB_DNS is required when CREATE_CLOUDFRONT=true so API/chat/socket origins can target the ALB." >&2
  exit 1
fi

oac_id="$(ensure_oac)"
distribution_config="$(mktemp)"
create_distribution_config "$oac_id" "$distribution_config"

echo "==> Creating CloudFront distribution for ${FRONTEND_BUCKET} and ${ALB_DNS}"
create_json="$(aws cloudfront create-distribution \
  --distribution-config "file://${distribution_config}")"
rm -f "$distribution_config"

distribution_id="$(jq -r '.Distribution.Id' <<<"$create_json")"
cloudfront_domain="$(jq -r '.Distribution.DomainName' <<<"$create_json")"

ensure_bucket_policy "$distribution_id"

echo "==> Waiting for CloudFront distribution ${distribution_id} to deploy"
aws cloudfront wait distribution-deployed --id "$distribution_id"

emit_outputs "$distribution_id" "$cloudfront_domain"
