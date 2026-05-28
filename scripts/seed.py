import asyncio
import sys
from sqlalchemy import select
from app.core.database import AsyncSessionLocal
from app.models.user import User, UserRole, UserStatus
from app.core.security import get_password_hash
from app.models.dataset import Dataset, Owner
import logging

logger = logging.getLogger(__name__)

async def seed():
    try:
        async with AsyncSessionLocal() as db:

            # one admin user
            result = await db.execute(
                select(User).where(User.email == "admin@admin.com")
            )
            admin = result.scalar_one_or_none()

            if not admin:
                admin = User(
                    first_name="Admin",
                    middle_name=None,
                    last_name="System",
                    email="admin@admin.com",
                    hashed_password=get_password_hash("admin"),
                    security_question="Default question",
                    hashed_security_answer=get_password_hash("admin"),
                    role=UserRole.ADMIN,
                    status= UserStatus.ACTIVE,
                )
                db.add(admin)

            #one client user
            result = await db.execute(
                select(User).where(User.email == "client@client.com")
            )
            client = result.scalar_one_or_none()
            
            if not client:
                client = User(
                    first_name="Client",
                    middle_name=None,
                    last_name="User",
                    email="client@client.com",
                    hashed_password=get_password_hash("client"),
                    security_question="Default question",
                    hashed_security_answer=get_password_hash("client"),
                    role=UserRole.CLIENT,
                    status= UserStatus.ACTIVE,
                )

                db.add(client)

            await db.commit()
            await db.refresh(admin)

            result = await db.execute(
                select(Owner).where(Owner.first_name == "Sample", Owner.last_name == "Owner")
            )
            sample_owner = result.scalar_one_or_none()
            
            if not sample_owner:
                sample_owner = Owner(
                    first_name="Sample",
                    last_name="Owner",
                    orcid_id="0000-0000-0000-0000",
                    user_id=admin.id
                )
                db.add(sample_owner)

            result = await db.execute(
                select(Dataset).where(Dataset.title == "Sample Dataset")
            )
            sample_dataset = result.scalar_one_or_none()

            if not sample_dataset:
                sample_dataset = Dataset(
                    title="Sample Dataset",
                    abstract="This is a sample abstract with enough content for frontend testing.",
                    description="This is a detailed description of the sample dataset created by the seed script for development and frontend testing purposes. It helps to populate the initial UI.",
                    keywords=["sample", "development", "frontend"],
                    keywords_number=3,
                    owners_number=1,
                    uploaded_by_user_id=admin.id,
                    is_deleted=False,
                )
                sample_dataset.owners.append(sample_owner)
                db.add(sample_dataset)

            await db.commit()

            logger.warning(
                "WARNING: Default users seeded with weak passwords. "
                "Do NOT use this in production environments."
            )
            
    except Exception as e:
        print(f"ERROR during seeding: {e}", file=sys.stderr)
        sys.exit(1) 


if __name__ == "__main__":
    asyncio.run(seed())