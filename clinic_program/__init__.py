"""The clinic program: observe a clinic's work, discover and price its problems, dispatch the right agent.
See docs/CLINIC_PROGRAM.md. Importing the package registers its hooks into both observers and agent_loop."""


def register() -> None:
    from clinic_program import dispatch, observation, openemr, recorder, vbc  # noqa: F401  (their tables)
    observation.register_hooks()
    dispatch.register_hooks()
