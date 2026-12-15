"""Side assignments and arms of the two open-plan cohorts."""

MODEL = "gpt-6.1-terra"
CALLS_PER_BOT = 4

# The first arm plays on the listed side of each game and the second arm on the other side.
COHORTS = {
    "optional": {
        "sides": ("red", "blue", "blue", "red", "red", "blue"),
        "arms": {"plan": "OPEN_PLAN", "chat": "OPEN_CHAT"},
    },
    "onboarding": {
        "sides": ("blue", "red", "red", "blue"),
        "arms": {"guided": "OPEN_PLAN_GUIDED", "available": "OPEN_PLAN"},
    },
}
