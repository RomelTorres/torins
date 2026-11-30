# torins-core

The Python core of Torins: the house model (schema v2) and its validation. The plan
extraction tools, edit tools, MCP server and geometry builder move in here in later
milestones.

```bash
uv run torins-core validate ../../examples/simple_house.json
uv run torins-core dump-schema ../schema/generated   # house.schema.json + default-materials.json
```
