"""Business-rule failures, shared by the REST API, MCP tools and the agent."""


class CommerceError(Exception):
    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.status = status
