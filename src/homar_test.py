"""Unit tests for homar.py module."""

from src.homar import _capabilities_for
from src.models.schemas import MyDeps, UserType


class TestCapabilityAccess:
    """Test which capabilities each user type gets."""

    def _ids(self, user_type: UserType) -> set[str]:
        return {c.id for c in _capabilities_for(MyDeps(user_type=user_type))}

    def test_admin_gets_everything(self):
        assert self._ids(UserType.ADMIN) == {
            "home_assistant",
            "todoist",
            "scheduling",
            "memory",
            "web_search",
            "google_calendar",
            "grocy",
            "image_generation",
            "humblebundle",
            "maintenance",
        }

    def test_default_gets_everything(self):
        assert self._ids(UserType.DEFAULT) == self._ids(UserType.ADMIN)

    def test_guest_gets_only_home_assistant_and_scheduling(self):
        assert self._ids(UserType.GUEST) == {"home_assistant", "scheduling"}

    def test_capability_list_is_not_shared_between_runs(self):
        guest = _capabilities_for(MyDeps(user_type=UserType.GUEST))
        guest.append(object())
        assert self._ids(UserType.GUEST) == {"home_assistant", "scheduling"}
