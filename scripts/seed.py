import asyncio
from sqlalchemy import select

from app.core.database import AsyncSessionLocal
from app.models.user import User, UserRole
from app.core.security import get_password_hash


async def seed():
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
                is_active=True,
            )

            db.add(admin)
            print("Admin user created")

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
                is_active=True,
            )

            db.add(client)
            print("Client user created")

        await db.commit()


if __name__ == "__main__":
    asyncio.run(seed())