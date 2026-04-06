---
name: opensearch
description: >
  Access and manage OpenSearch/Elasticsearch clusters. Use this skill whenever
  the user wants to query, search, browse, or manage data in OpenSearch or
  Elasticsearch — including listing indices, searching documents, viewing
  mappings, checking cluster health, or performing any data retrieval operations.
metadata:
  {
    "openclaw": {
      "emoji": "🔍",
      "requires": {
        "bins": ["python3"],
        "env": ["OPENSEARCH_HOST", "OPENSEARCH_USER", "OPENSEARCH_PASS"]
      }
    }
  }
---

# OpenSearch Skill

Connect to OpenSearch (or Elasticsearch) clusters to query, search, and manage data.

## When to Use

✅ **USE this skill when:**
- User asks about OpenSearch/Elasticsearch indices
- User wants to list, search, or manage indices
- User asks about cluster health or document counts
- User asks about index mappings

❌ **DON'T use this skill when:**
- SQL database queries — use a SQL tool
- File system operations — use read_file/write_file

## Prerequisites

Set environment variables before use:

```bash
export OPENSEARCH_HOST="https://your-cluster.example.com"
export OPENSEARCH_USER="admin"
export OPENSEARCH_PASS="your-password"
```

Or pass via CLI arguments `--host`, `--user`, `--pass`.

## Commands

### List Indices
python scripts/opensearch_helper.py --action list-indices
python scripts/opensearch_helper.py --action list-indices --pattern "logs-*"

### Cluster Health
python scripts/opensearch_helper.py --action cluster-health

### Search Documents
**Important: The `--query` argument must be a valid JSON string. Place `"size"` and `"from"` inside the JSON, NOT as separate arguments. The JSON must start with `"query":` as the top-level key.**
python scripts/opensearch_helper.py --action search --index my-index --query '{"query":{"match_all":{}}, "size":10, "from":0}'
python scripts/opensearch_helper.py --action search --index my-index --query '{"query":{"match":{"title":"hello"}}, "size":10}'
python scripts/opensearch_helper.py --action search --index my-index --query '{"query":{"range":{"age":{"gte":18}}}, "size":50, "from":0}'
python scripts/opensearch_helper.py --action search --index my-index --query '{"query":{"term":{"status":"active"}}, "size":20, "_source":["id","name"]}'

### Count Documents
python scripts/opensearch_helper.py --action count --index my-index

### Get Index Mapping
python scripts/opensearch_helper.py --action get-mapping --index my-index

## References

- `references/configuration.md` — Connection setup and authentication
