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


# a stack made by 1.8 with every option on (values are made up)
OLD = f"""name: scanarr

x-logging: &logs
  driver: json-file

services:
  init:
    logging: *logs
    image: {stack.IMAGE}:1.8.2
    environment:
      SCANARR_PASSWORD: "pw"
      SCANARR_JELLYFIN: "1"
      SCANARR_JELLYFIN_PORT: "8096"
      SCANARR_TAILSCALE: "1"
      SCANARR_TS_KEY: "tskey-auth-secret"
      SCANARR_TS_HTTPS: "0"
      SCANARR_FLARESOLVERR: "1"
      SCANARR_UPDATER: "1"

  qbittorrent:
    logging: *logs
    image: lscr.io/linuxserver/qbittorrent:5.3.1
    depends_on: {{init: {{condition: service_completed_successfully}}}}

  prowlarr:
    logging: *logs
    image: lscr.io/linuxserver/prowlarr:3.1.0
    depends_on: {{init: {{condition: service_completed_successfully}}}}
    volumes:
      - "/host_mnt/c/Config/prowlarr:/config"

  scanarr:
    logging: *logs
    image: {stack.IMAGE}:1.8.2
    ports:
      - "9797:9797"

  updater:   # optional
    logging: *logs
    image: {stack.IMAGE}:1.8.2

  flaresolverr:   # optional
    logging: *logs
    image: ghcr.io/flaresolverr/flaresolverr:v3.5.2

  jellyfin:   # optional media player
    logging: *logs
    image: lscr.io/linuxserver/jellyfin:latest
    ports:
      - "8096:8096"

  tailscale:   # optional
    logging: *logs
    image: tailscale/tailscale:stable
    environment:
      TS_AUTHKEY: "tskey-auth-secret"

networks:
  scanarr:
    driver: bridge
"""


def test_rewrite_moves_all_scanarr_images_and_pins():
    new = agent.rewrite(COMPOSE, "1.1.0", {"qbittorrent": "lscr.io/linuxserver/qbittorrent:5.4.0"})
    assert new.count(f"{stack.IMAGE}:1.1.0") == 3 and "1.0.0" not in new
    assert "qbittorrent:5.4.0" in new
    assert "prowlarr:3.1.0" in new           # an update to a version before 1.9 leaves Prowlarr alone
    assert agent.current_versions(new)["scanarr"] == "1.1.0"


def test_update_to_1_9_takes_out_the_retired_apps():
    yaml = __import__("pytest").importorskip("yaml")
    new = agent.rewrite(OLD, "1.9.0", {"qbittorrent": "lscr.io/linuxserver/qbittorrent:5.3.1"})
    d = yaml.safe_load(new)
    assert set(d["services"]) == {"init", "qbittorrent", "scanarr", "updater"}
    assert set(d["networks"]) == {"scanarr"} and d["name"] == "scanarr"
    env = d["services"]["init"]["environment"]
    assert env == {"SCANARR_PASSWORD": "pw", "SCANARR_UPDATER": "1"}      # the Tailscale key is gone too
    assert "tskey" not in new and "\n\n\n" not in new
    assert d["services"]["scanarr"]["ports"] == ["9797:9797"]
    assert agent.services(agent.current_versions(new)) == ["qbittorrent", "scanarr"]
    assert agent.rewrite(new, "1.9.1", {}) == new.replace("1.9.0", "1.9.1")    # nothing left to take out


def test_update_to_1_9_removes_orphans_and_says_so(tmp_path, monkeypatch):
    f = tmp_path / "compose.yml"
    f.write_text(OLD, encoding="utf-8")
    calls = []
    monkeypatch.setattr(agent, "COMPOSE", str(f))
    monkeypatch.setattr(agent, "pull", lambda img: None)
    monkeypatch.setattr(agent, "healthy", lambda timeout=240: True)
    monkeypatch.setattr(agent, "refresh_self", lambda delay=3: False)

    def docker(*args, timeout=600):
        calls.append(args)
        if "versions" in args:
            return 0, '{"scanarr": "1.9.0", "qbittorrent": "lscr.io/linuxserver/qbittorrent:5.3.1"}', ""
        return 0, "", ""
    monkeypatch.setattr(agent, "docker", docker)
    agent.run_update("1.9.0")
    up = [c for c in calls if "up" in c][0]
    assert "--remove-orphans" in up and up[-2:] == ("qbittorrent", "scanarr")
    assert agent.JOB["ok"] is True
    assert any(s["name"].startswith("Remove Prowlarr, Flaresolverr, Jellyfin, Tailscale") for s in agent.JOB["steps"])
    assert (tmp_path / "compose.yml.before-1.8.2").read_text(encoding="utf-8") == OLD   # the rollback copy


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
    d = yaml.safe_load(stack.compose(answers(updater=True)))
    assert d["services"] and all(s["logging"]["options"]["max-size"] == "10m" for s in d["services"].values())
