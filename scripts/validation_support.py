"""Shared safeguards for opt-in synthetic validation runners."""
import subprocess


def review_state(command, task):
    state = command("status", task_id=task)
    review = command("review", task_id=task)
    if state["state"] == "paused":
        raise RuntimeError("Main request paused")
    proposal = review["delegation"]
    if proposal:
        if proposal["state"] == "interrupted":
            raise RuntimeError("Reviewer request interrupted")
        if proposal["state"] == "approval":
            raise RuntimeError("Review requires explicit disclosure approval")
    return state, review


def stop_process(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
