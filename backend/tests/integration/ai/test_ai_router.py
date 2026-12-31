import threading
from unittest.mock import patch


async def test_interpret_does_not_block_the_event_loop(client, auth_headers):
    """The Azure client is synchronous, so it must run on another thread (#29)."""
    ran_on = []

    def generate(text, current_workflow):
        ran_on.append(threading.current_thread())
        raise ValueError("not a workflow")

    with patch("ai.routes.ai_router.AiService.generate_workflow", generate):
        response = await client.post(
            "/api/ai/interpret",
            json={"text": "hi", "current_workflow": None},
            headers=auth_headers,
        )

    assert ran_on and ran_on[0] is not threading.current_thread()
    # Errors raised in the thread still reach the handler.
    assert response.json()["success"] is False
    assert "rephrasing" in response.json()["error"]
