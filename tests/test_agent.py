from app import agent, stack, updates

COMPOSE = f"""services:
  init:
    image: {stack.IMAGE}:1.0.0
  qbittorrent:
    image: lscr.io/linuxserver/qbittorrent:5.3.1
  prowlarr:
    image: lscr.io/linuxserver/prowlarr:3.1.0
  scanarr:
    image: {stack.IMAGE}:1.0.0
  updater:
    image: {stack.IMAGE}:1.0.0
"""


def test_rewrite_moves_all_scanarr_images_and_pins():
    new = agent.rewrite(COMPOSE, "1.1.0", {"qbittorrent": "lscr.io/linuxserver/qbittorrent:5.4.0",
                                           "prowlarr": "lscr.io/linuxserver/prowlarr:3.2.0"})
    assert new.count(f"{stack.IMAGE}:1.1.0") == 3 and "1.0.0" not in new
    assert "qbittorrent:5.4.0" in new and "prowlarr:3.2.0" in new
    assert agent.current_versions(new)["scanarr"] == "1.1.0"


def test_rewrite_ignores_odd_pins():
    new = agent.rewrite(COMPOSE, "1.1.0", {"qbittorrent": "evil; rm -rf /"})
    assert "qbittorrent:5.3.1" in new


def test_version_compare():
    assert updates.newer("1.10.0", "1.9.9") and updates.newer("v2.0.0", "1.99.99")
    assert not updates.newer("1.0.0", "1.0.0") and not updates.newer("garbage", "1.0.0")


def test_update_adds_docker_log_limits_once():
    yaml = __import__("pytest").importorskip("yaml")
    new = agent.rewrite(COMPOSE, "1.1.0", {})
    d = yaml.safe_load(new)
    assert all(s["logging"]["options"] == {"max-size": "10m", "max-file": "3"} for s in d["services"].values())
    again = agent.rewrite(new, "1.2.0", {})
    assert again.count("x-logging") == 1 and yaml.safe_load(again)["services"]["scanarr"]["logging"]


def test_new_stacks_have_docker_log_limits():
    yaml = __import__("pytest").importorskip("yaml")
    from tests.test_stack import answers
    d = yaml.safe_load(stack.compose(answers(jellyfin=True, flaresolverr=True, updater=True)))
    assert d["services"] and all(s["logging"]["options"]["max-size"] == "10m" for s in d["services"].values())
