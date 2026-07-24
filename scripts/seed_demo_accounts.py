import os
import sys
from pathlib import Path

# Add backend directory to sys.path to allow imports from app
backend_dir = Path(__file__).parent.parent / "backend"
sys.path.insert(0, str(backend_dir))

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import models
from app.core.security import get_password_hash

def main():
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        print("ERROR: DATABASE_URL environment variable is not set.")
        sys.exit(1)

    if not database_url.startswith("sqlite:///"):
        print("ERROR: This script must only be run with a local SQLite database (sqlite:///).")
        print(f"Current DATABASE_URL: {database_url}")
        sys.exit(1)

    print(f"Connecting to database: {database_url}")
    engine = create_engine(database_url)
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    
    db = SessionLocal()
    try:
        users_to_seed = [
            {
                "email": "hr.demo@example.com",
                "full_name": "Demo HR Manager",
                "role": "hr",
                "password": "Strong!Pass123"
            },
            {
                "email": "candidate.demo01@example.com",
                "full_name": "Demo Candidate 01",
                "role": "candidate",
                "password": "Strong!Pass123"
            },
            {
                "email": "candidate.demo02@example.com",
                "full_name": "Demo Candidate 02",
                "role": "candidate",
                "password": "Strong!Pass123"
            },
            {
                "email": "candidate.demo03@example.com",
                "full_name": "Demo Candidate 03",
                "role": "candidate",
                "password": "Strong!Pass123"
            }
        ]

        for u in users_to_seed:
            existing_user = db.query(models.User).filter(models.User.email == u["email"]).first()
            if existing_user:
                print(f"User {u['email']} already exists. Updating fields...")
                existing_user.full_name = u["full_name"]
                existing_user.role = u["role"]
                existing_user.hashed_password = get_password_hash(u["password"])
                user_id = existing_user.id
            else:
                print(f"Creating user {u['email']}...")
                new_user = models.User(
                    email=u["email"],
                    full_name=u["full_name"],
                    role=u["role"],
                    hashed_password=get_password_hash(u["password"])
                )
                db.add(new_user)
                db.flush()
                user_id = new_user.id
            
            # If HR, ensure a minimal company exists
            if u["role"] == "hr":
                company = db.query(models.Company).filter(models.Company.owner_user_id == user_id).first()
                if not company:
                    print(f"Creating minimal Company record for HR user {u['email']}...")
                    new_company = models.Company(
                        owner_user_id=user_id,
                        name=f"{u['full_name']}'s Demo Company"
                    )
                    db.add(new_company)
                else:
                    print(f"Company already exists for HR user {u['email']}.")

        db.commit()
        print("\nDemo accounts seeded successfully.")
    except Exception as e:
        db.rollback()
        print(f"ERROR: Failed to seed demo accounts: {e}")
        sys.exit(1)
    finally:
        db.close()

if __name__ == "__main__":
    main()
