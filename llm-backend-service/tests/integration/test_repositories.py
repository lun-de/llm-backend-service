from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.conversation_repository import ConversationRepository
from app.repositories.message_repository import MessageRepository


async def test_repository_crud_and_user_isolation(db_session: AsyncSession) -> None:
    conversations = ConversationRepository(db_session)
    messages = MessageRepository(db_session)
    created = await conversations.create(user_id="user-a", title="A")
    await messages.create(
        conversation_id=created.id,
        role="user",
        content={"type": "text", "text": "hello"},
        token_count=1,
    )
    await db_session.commit()

    assert await conversations.get_for_user(created.id, "user-a") is not None
    assert await conversations.get_for_user(created.id, "user-b") is None
    assert len(await conversations.list_for_user("user-a", limit=20, offset=0)) == 1
    assert await messages.count_for_conversation(created.id) == 1
    assert (await messages.list_recent(created.id, limit=10))[0].content["text"] == "hello"
    assert await conversations.delete_for_user(created.id, "user-b") is False
