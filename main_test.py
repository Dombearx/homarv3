"""Unit tests for main.py utility functions."""

import contextlib
from unittest.mock import Mock

import discord
import pytest
from pydantic_ai import ModelResponse, TextPart

import main

from main import _message_content, _sanitize_thread_name
from src.models.schemas import UserType
from src.scheduler import DeliveryError
from src.store import Job, Store


class TestSanitizeThreadName:
    """Test the _sanitize_thread_name function."""

    def test_sanitize_normal_string(self):
        """Test sanitizing a normal string."""
        result = _sanitize_thread_name("Hello World")
        assert result == "Hello World"

    def test_sanitize_empty_string(self):
        """Test sanitizing an empty string returns default."""
        result = _sanitize_thread_name("")
        assert result == "discussion"

    def test_sanitize_none(self):
        """Test sanitizing None returns default."""
        result = _sanitize_thread_name(None)
        assert result == "discussion"

    def test_sanitize_whitespace_only(self):
        """Test sanitizing whitespace-only string returns default."""
        result = _sanitize_thread_name("   ")
        assert result == "discussion"

    def test_sanitize_multiple_spaces(self):
        """Test multiple consecutive spaces are collapsed."""
        result = _sanitize_thread_name("Hello    World")
        assert result == "Hello World"

    def test_sanitize_special_characters(self):
        """Test special characters are removed."""
        result = _sanitize_thread_name("Hello@World#Test!")
        assert result == "HelloWorldTest"

    def test_sanitize_allowed_special_chars(self):
        """Test allowed special characters are kept."""
        result = _sanitize_thread_name("Hello-World (test)")
        assert result == "Hello-World (test)"

    def test_sanitize_max_length(self):
        """Test string is truncated to max length."""
        long_string = "a" * 50
        result = _sanitize_thread_name(long_string)
        assert len(result) == 30
        assert result == "a" * 30

    def test_sanitize_max_length_custom(self):
        """Test custom max length."""
        long_string = "abcdefghij"
        result = _sanitize_thread_name(long_string, max_len=5)
        assert len(result) == 5
        assert result == "abcde"


class TestGetActualMessage:
    """Test the _message_content function."""

    def test_message_content_regular(self):
        """Test getting message content from regular message."""
        mock_message = Mock()
        mock_message.content = "Hello, world!"
        mock_message.attachments = []

        result = _message_content(mock_message)
        assert isinstance(result, list)
        assert len(result) == 1
        assert result[0] == "Hello, world!"

    def test_message_content_with_image(self):
        """Test message with image attachment."""
        from pydantic_ai import ImageUrl

        mock_message = Mock()
        mock_message.content = "Look at this image"
        mock_attachment = Mock()
        mock_attachment.content_type = "image/png"
        mock_attachment.url = "https://example.com/image.png"
        mock_message.attachments = [mock_attachment]

        result = _message_content(mock_message)

        assert isinstance(result, list)
        assert len(result) == 2
        assert result[0] == "Look at this image"
        assert isinstance(result[1], ImageUrl)
        assert result[1].url == "https://example.com/image.png"

    def test_message_content_image_only(self):
        """Test message with only image, no text."""
        from pydantic_ai import ImageUrl

        mock_message = Mock()
        mock_message.content = ""
        mock_attachment = Mock()
        mock_attachment.content_type = "image/jpeg"
        mock_attachment.url = "https://example.com/photo.jpg"
        mock_message.attachments = [mock_attachment]

        result = _message_content(mock_message)

        assert isinstance(result, list)
        assert len(result) == 1
        assert isinstance(result[0], ImageUrl)
        assert result[0].url == "https://example.com/photo.jpg"

    def test_message_content_multiple_images(self):
        """Test message with multiple images."""
        from pydantic_ai import ImageUrl

        mock_message = Mock()
        mock_message.content = "Check these out"
        mock_attachment1 = Mock()
        mock_attachment1.content_type = "image/png"
        mock_attachment1.url = "https://example.com/image1.png"
        mock_attachment2 = Mock()
        mock_attachment2.content_type = "image/jpeg"
        mock_attachment2.url = "https://example.com/image2.jpg"
        mock_message.attachments = [mock_attachment1, mock_attachment2]

        result = _message_content(mock_message)

        assert isinstance(result, list)
        assert len(result) == 3
        assert result[0] == "Check these out"
        assert isinstance(result[1], ImageUrl)
        assert result[1].url == "https://example.com/image1.png"
        assert isinstance(result[2], ImageUrl)
        assert result[2].url == "https://example.com/image2.jpg"

    def test_message_content_non_image_attachment(self):
        """Test message with non-image attachment (should be ignored)."""
        mock_message = Mock()
        mock_message.content = "Here's a PDF"
        mock_attachment = Mock()
        mock_attachment.content_type = "application/pdf"
        mock_attachment.url = "https://example.com/document.pdf"
        mock_message.attachments = [mock_attachment]

        result = _message_content(mock_message)

        # Non-image attachments should be ignored
        assert isinstance(result, list)
        assert len(result) == 1
        assert result[0] == "Here's a PDF"

    def test_message_content_empty(self):
        """Test message with no content."""
        mock_message = Mock()
        mock_message.content = ""
        mock_message.attachments = []

        result = _message_content(mock_message)

        # Empty message should return empty list
        assert isinstance(result, list)
        assert len(result) == 0


class FakeThread:
    """Records what the bot sends; message IDs count up from 100."""

    id = 7

    def __init__(self):
        self.sent = []

    async def send(self, text=None, **kwargs):
        self.sent.append((text, kwargs))
        return Mock(id=99 + len(self.sent))

    @contextlib.asynccontextmanager
    async def typing(self):
        yield


@pytest.mark.asyncio
class TestRunJob:
    """Test how a scheduled command is announced and executed."""

    @pytest.fixture
    def thread(self, monkeypatch):
        thread = FakeThread()
        monkeypatch.setattr(main, "bot", Mock(get_channel=lambda id_: thread))
        monkeypatch.setattr(main, "store", Store(":memory:"))
        return thread

    @pytest.fixture
    def runs(self, monkeypatch):
        runs = []

        async def fake_run(new_message, history, deps):
            runs.append((new_message, history, deps))
            answer = ModelResponse(parts=[TextPart("Zgaszone.")])
            return "Zgaszone.", [answer], []

        monkeypatch.setattr(main, "run_homar_with_history", fake_run)
        return runs

    job = Job("Zgaś światło", 0, 7, "guest", user_id="5", username="Ala")

    async def test_runs_with_permissions_of_the_person_who_scheduled(
        self, thread, runs
    ):
        await main._run_job(self.job, missed=False)
        ((prompt, history, deps),) = runs
        assert prompt == ["[Zaplanowane polecenie] Zgaś światło"]
        assert history == []
        assert deps.is_scheduled_run
        assert (deps.user_type, deps.user_id) == (UserType.GUEST, "5")
        assert [text for text, _ in thread.sent] == [
            "⏰ <@5> Zgaś światło",
            "Zgaszone.",
        ]
        # A later question in the thread sees what was done
        assert main.store.runs([100])[100].reply_ids == [101]

    async def test_announcement_cannot_ping_everyone(self, thread, runs):
        await main._run_job(self.job, missed=False)
        mentions = thread.sent[0][1]["allowed_mentions"]
        assert mentions.everyone is False and mentions.roles is False

    async def test_missed_command_is_only_reported(self, thread, runs):
        await main._run_job(self.job, missed=True)
        assert runs == []
        assert "nie wykonałem: Zgaś światło" in thread.sent[0][0]

    async def test_unreachable_discord_is_retried_and_deleted_thread_is_not(
        self, thread, runs, monkeypatch
    ):
        async def fails(*args, **kwargs):
            raise error

        monkeypatch.setattr(thread, "send", fails)
        error = OSError("no network")
        with pytest.raises(DeliveryError):
            await main._run_job(self.job, missed=False)
        error = discord.NotFound(Mock(status=404, reason=""), "gone")
        await main._run_job(self.job, missed=False)
        assert runs == []
