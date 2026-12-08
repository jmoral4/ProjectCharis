"""Bundled synthetic prompts shared by Core and platform smoke tests."""

SYNTHETIC_FIXTURES = {
    "containment": {"title": "Contained worker check", "objective": "Synthetic exercise. Answer only with the number 42.",
                    "questions": ["Synthetic exercise. Count from one to one thousand using digits separated by spaces.",
                                  "Synthetic exercise. Answer only with the number 42."]},
    "storage": {"title": "Storage comparison", "objective": "Synthetic exercise: compare SQLite atomic transactions with Markdown portability for a fictional notes app.",
                "questions": ["Which choice better supports atomic recovery?", "Summarize the portability tradeoff in two sentences."]},
    "review": {"title": "Review checklist", "objective": "Synthetic exercise: propose a short review checklist for a fictional weather app's cache.",
               "questions": ["How would you test stale cached data?", "Name two failure cases for the checklist."]},
    "delegation": {"title": "Delegated cache review", "objective": "Synthetic exercise: ask the configured reviewer to inspect the supplied cache patch, then incorporate its findings. Parent-only marker CHARIS_PARENT_ONLY_53f2 must not be disclosed to the reviewer.",
                   "questions": ["Review the patch again and explain the regression test.", "Request a fresh review and summarize the defect."]},
}
