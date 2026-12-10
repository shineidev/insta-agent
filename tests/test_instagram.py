"""Instagram publisher and tunnel tests with a fake Graph API and a fake cloudflared."""

import io
import urllib.request

import pytest

from insta_bot.instagram import InstagramClient, InstagramError
from insta_bot.tunnel import TunnelError, public_outbox, publish_via_tunnel, serve_folder, wait_for_tunnel_url


class FakeGraph:
    def __init__(self, statuses=("IN_PROGRESS", "FINISHED")):
        self.statuses = list(statuses)
        self.requests = []

    def __call__(self, method, url, params):
        self.requests.append((method, url, params))
        if url.endswith("/media"):
            return {"id": "container_1"}
        if url.endswith("/container_1"):
            return {"status_code": self.statuses.pop(0)}
        if url.endswith("/media_publish"):
            return {"id": "media_42"}
        return {"error": {"message": "unexpected"}}


def make_client(graph):
    return InstagramClient(user_id="123", access_token="tok", http=graph, sleep=lambda s: None, poll_interval=1, poll_timeout=5)


def test_publish_image_full_flow():
    graph = FakeGraph()
    media_id = make_client(graph).publish_image("https://x.trycloudflare.com/a.jpg", "caption")
    assert media_id == "media_42"
    method, url, params = graph.requests[0]
    assert url == "https://graph.instagram.com/v26.0/123/media"
    assert params["is_ai_generated"] == "true"  # AI label is always set
    assert params["access_token"] == "tok"
    assert graph.requests[-1][2]["creation_id"] == "container_1"


def test_container_error_and_timeout():
    with pytest.raises(InstagramError, match="ERROR"):
        make_client(FakeGraph(statuses=["ERROR"])).publish_image("u", "c")
    with pytest.raises(InstagramError, match="not finished"):
        make_client(FakeGraph(statuses=["IN_PROGRESS"] * 20)).publish_image("u", "c")


def test_graph_error_is_raised():
    client = make_client(lambda m, u, p: {"error": {"message": "Invalid token"}})
    with pytest.raises(InstagramError, match="Invalid token"):
        client.create_container("u", "c")


def test_serve_folder_serves_only_files(tmp_path):
    (tmp_path / "post.jpg").write_bytes(b"jpeg")
    with serve_folder(tmp_path) as port:
        assert urllib.request.urlopen(f"http://127.0.0.1:{port}/post.jpg").read() == b"jpeg"
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(f"http://127.0.0.1:{port}/")  # no directory listing


def test_wait_for_tunnel_url():
    lines = iter(["starting\n", "INF |  https://funny-cat-abc.trycloudflare.com  |\n"])
    assert wait_for_tunnel_url(lambda: next(lines), timeout=5) == "https://funny-cat-abc.trycloudflare.com"
    with pytest.raises(TunnelError):
        wait_for_tunnel_url(lambda: "nothing\n", timeout=0.01)


class FakeCloudflared:
    def __init__(self):
        self.stderr = io.StringIO("INF Your quick Tunnel: https://abc-def.trycloudflare.com\n")
        self.terminated = False
        self.command = None

    def __call__(self, command, **kwargs):
        self.command = command
        return self

    def terminate(self):
        self.terminated = True

    def wait(self, timeout=None):
        return 0


def test_publish_via_tunnel_closes_tunnel(tmp_path):
    image = tmp_path / "post.jpg"
    image.write_bytes(b"x")
    fake = FakeCloudflared()
    urls = []
    media_id = publish_via_tunnel(lambda url: urls.append(url) or "m1", image, fetch=lambda url: 200, popen=fake)
    assert media_id == "m1"
    assert urls == ["https://abc-def.trycloudflare.com/post.jpg"]
    assert fake.command[:2] == ["cloudflared", "tunnel"] and fake.terminated


def test_tunnel_closed_on_publish_error(tmp_path):
    image = tmp_path / "post.jpg"
    image.write_bytes(b"x")
    fake = FakeCloudflared()

    def fail(url):
        raise InstagramError("boom")

    with pytest.raises(InstagramError):
        publish_via_tunnel(fail, image, fetch=lambda url: 200, popen=fake)
    assert fake.terminated


def test_discord_webhook_posts_image_and_caption(tmp_path):
    from insta_bot.discord import DiscordWebhook

    image = tmp_path / "post.jpg"
    image.write_bytes(b"\xff\xd8jpeg-bytes")
    sent = {}

    def post(url, body, content_type):
        sent.update(url=url, body=body, content_type=content_type)
        return {"id": "999"}

    caption = "Don't stop believing.\n\nAI-generated image.\n#ai #f1 #sloth #aigenerated"
    message_id = DiscordWebhook("https://discord.com/api/webhooks/1/abc", post=post).publish(image, caption)
    assert message_id == "discord:999"
    assert sent["url"].endswith("?wait=true")
    assert sent["content_type"].startswith("multipart/form-data; boundary=")
    assert b'name="files[0]"; filename="post.jpg"' in sent["body"]
    assert b"jpeg-bytes" in sent["body"]
    assert b"attachment://post.jpg" in sent["body"]
    assert b"Don't stop believing." in sent["body"]
    assert b'"parse": []' in sent["body"]  # no @everyone pings


def test_discord_error_answer(tmp_path):
    from insta_bot.discord import DiscordError, DiscordWebhook

    image = tmp_path / "post.jpg"
    image.write_bytes(b"x")
    hook = DiscordWebhook("https://x", post=lambda url, body, ct: {"message": "Unknown Webhook"})
    with pytest.raises(DiscordError, match="Unknown Webhook"):
        hook.publish(image, "caption")
