## Summary

- What changed and why?

## Type of Change

- [ ] Bug fix
- [ ] New feature / adapter / MCP tool
- [ ] Documentation / tests / CI

## Safety & Quality Checklist

- [ ] Followed universal power sign conventions (`pv >= 0`, `load >= 0`, `battery >= 0` + `is_charging`, `grid > 0` import / `< 0` export).
- [ ] Any hardware write operation defaults to `dry_run=True` and honors `SOLAR_ALLOW_CONTROL=1`.
- [ ] Added or updated offline tests under `tests/` (`pytest --cov=solar_monitor --cov-fail-under=85`).
- [ ] Passed `ruff check src tests` with zero warnings.
- [ ] Verified zero secrets, `.env`, API tokens, or personal `*.db` files are staged.
- [ ] Updated `CHANGELOG.md` and relevant docs (`README.md`, `docs/adapters.md`, `docs/mcp.md`).
