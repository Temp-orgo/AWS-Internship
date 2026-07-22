from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)
response = client.post(
    "/auth/register",
    json={
        "email": "student@example.edu",
        "full_name": "Student User",
        "password": "password123",
    },
)
print("REGISTER", response.status_code, response.text)
