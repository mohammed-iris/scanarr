from app import activity
from tests.test_flow import env  # noqa: F401 (autouse: temporary config folder)


def test_show_dir_finds_language_folder_and_ignores_lookalikes():
    for p in ["/m/TV/Old Dark/Season 01/b.mkv", "/m/TV/German/Dark/Season 01/a.mkv", "/m/TV/My_Show/S1/c.mkv"]:
        activity.library_add(p)
    assert activity.library_show_dir("/m/TV", "Dark") == "/m/TV/German/Dark"
    assert activity.library_show_dir("/m/TV", "My_Show") == "/m/TV/My_Show"
    assert activity.library_show_dir("/m/TV", "My%Show") is None
    assert activity.library_show_dir("/m/TV", "Missing") is None
