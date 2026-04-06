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
python scripts/opensearch_helper.py --action search --index my-index --query '{"match_all":{}}'

### Count Documents
python scripts/opensearch_helper.py --action count --index my-index

### Get Index Mapping
python scripts/opensearch_helper.py --action get-mapping --index my-index

## References

- `references/configuration.md` — Connection setup and authentication
