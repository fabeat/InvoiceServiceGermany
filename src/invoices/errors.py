from invoices.contracts import Record


class Error(Record):
    code: str
    message: str
    field: str | None
    request_id: str


class Problem(Exception):
    def __init__(self, status: int, code: str, message: str, field: str | None = None):
        self.status = status
        self.code = code
        self.message = message
        self.field = field
