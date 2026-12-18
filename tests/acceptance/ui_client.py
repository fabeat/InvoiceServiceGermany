from html.parser import HTMLParser

from fastapi.testclient import TestClient

ORIGIN = "https://invoices.example.test"
PROVIDER = "https://id.example.test"
SECRET = "UiProxySecretForSyntheticTests0123456789ABCDEF"
UI_VARIABLES = ("UI_ENABLED", "UI_ORIGIN", "UI_PROXY_SECRET", "UI_PROVIDER", "UI_ACCESS")


class CsrfMetadata(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.token: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        if tag == "meta" and attributes.get("name") == "csrf-token":
            self.token = attributes.get("content")


def proxy(subject: str = "user-123") -> dict[str, str]:
    return {"Remote-Sub": subject, "X-UI-Proxy-Secret": SECRET}


def csrf(client: TestClient, subject: str = "user-123") -> str:
    response = client.get("/ui/", headers=proxy(subject))
    assert response.status_code == 200
    metadata = CsrfMetadata()
    metadata.feed(response.text)
    assert metadata.token
    return metadata.token


def post_headers(client: TestClient, subject: str = "user-123") -> dict[str, str]:
    return {**proxy(subject), "Origin": ORIGIN, "X-CSRF-Token": csrf(client, subject)}
