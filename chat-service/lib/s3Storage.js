import { PutObjectCommand, S3Client } from "@aws-sdk/client-s3";
import crypto from "node:crypto";
import path from "node:path";
import "./env.js";

const DATA_URI_PATTERN = /^data:([^;,]+)?(;base64)?,(.*)$/s;

const region = process.env.AWS_REGION || process.env.S3_REGION || "us-east-1";
const endpoint = process.env.S3_ENDPOINT_URL || "";
const bucket = process.env.S3_BUCKET || "";
const publicBaseUrl = (process.env.S3_PUBLIC_BASE_URL || "").replace(/\/$/, "");
const uploadPrefix = (process.env.CHAT_UPLOAD_PREFIX || "chat-service").replace(
  /^\/+|\/+$/g,
  "",
);
const maxImageBytes = Number(
  process.env.CHAT_MAX_IMAGE_BYTES || 5 * 1024 * 1024,
);

const hasStaticCredentials =
  Boolean(process.env.AWS_ACCESS_KEY_ID) &&
  Boolean(process.env.AWS_SECRET_ACCESS_KEY);

const clientConfig = { region };

if (endpoint) {
  clientConfig.endpoint = endpoint;
  clientConfig.forcePathStyle = process.env.S3_FORCE_PATH_STYLE !== "false";
}

if (hasStaticCredentials) {
  clientConfig.credentials = {
    accessKeyId: process.env.AWS_ACCESS_KEY_ID,
    secretAccessKey: process.env.AWS_SECRET_ACCESS_KEY,
    sessionToken: process.env.AWS_SESSION_TOKEN || undefined,
  };
}

const s3 = new S3Client(clientConfig);

function isHttpUrl(value) {
  return /^https?:\/\//i.test(String(value || ""));
}

function extensionForContentType(contentType) {
  if (!contentType) return ".bin";
  if (contentType === "image/jpeg") return ".jpg";
  if (contentType === "image/png") return ".png";
  if (contentType === "image/gif") return ".gif";
  if (contentType === "image/webp") return ".webp";
  return `.${
    contentType
      .split("/")
      .pop()
      ?.replace(/[^A-Za-z0-9]/g, "") || "bin"
  }`;
}

function parseImagePayload(value) {
  const input = String(value || "").trim();
  if (!input || isHttpUrl(input)) return null;

  const dataUriMatch = input.match(DATA_URI_PATTERN);
  if (dataUriMatch) {
    const contentType = dataUriMatch[1] || "application/octet-stream";
    const isBase64 = Boolean(dataUriMatch[2]);
    const body = dataUriMatch[3] || "";
    return {
      contentType,
      buffer: isBase64
        ? Buffer.from(body, "base64")
        : Buffer.from(decodeURIComponent(body)),
    };
  }

  return {
    contentType: "image/jpeg",
    buffer: Buffer.from(input, "base64"),
  };
}

function publicUrlForKey(key) {
  if (publicBaseUrl) return `${publicBaseUrl}/${key}`;
  if (endpoint) return `${endpoint.replace(/\/$/, "")}/${bucket}/${key}`;
  return `https://${bucket}.s3.${region}.amazonaws.com/${key}`;
}

export async function uploadImageToS3(value, { folder, ownerId } = {}) {
  if (!value || isHttpUrl(value)) return value;
  if (!bucket) return value;

  const parsed = parseImagePayload(value);
  if (!parsed) return value;
  if (parsed.buffer.length > maxImageBytes) {
    throw new Error(`Image upload exceeds ${maxImageBytes} bytes.`);
  }

  const objectKey = path.posix.join(
    uploadPrefix,
    folder || "images",
    String(ownerId || "anonymous"),
    `${crypto.randomUUID()}${extensionForContentType(parsed.contentType)}`,
  );

  await s3.send(
    new PutObjectCommand({
      Bucket: bucket,
      Key: objectKey,
      Body: parsed.buffer,
      ContentType: parsed.contentType,
    }),
  );

  return publicUrlForKey(objectKey);
}
