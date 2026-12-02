# Simplicity

Less code is more. Simple code is the default, not a later cleanup.

- Implement only what the current task requires
- Do not add a class, wrapper, interface, or "utils" module for one call site. Exception: the extension points listed in AGENTS.md (external systems and interchangeable formats) always sit behind their interface
- Prefer a function over a class when there is no state to manage
- Do not duplicate a framework feature (FastAPI, SQLAlchemy, Pydantic, React) with a custom layer
- Do not reinvent the wheel: use the framework or a mature library before writing infrastructure code
- If two similar blocks exist, extract once — not before
- Delete unused imports, dead branches, and commented-out code

## Comments

Comment only non-obvious intent or constraints, and write the reason itself. Do not point to where something was decided.

```python
# Good
# Reuse the key so the provider returns the original booking instead of a duplicate.

# Bad
# Booking retries (Decision 4): reuse the key.
# Per TASK-3.1 / architecture §10, keep the same key.
```

Decision numbers, task and epic IDs, spec sections, and PR numbers come from plans and documents that change over time. A reader of the code cannot resolve them. If the reason matters, write it out in one line. If it does not, drop the comment.
