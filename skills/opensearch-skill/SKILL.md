---
name: opensearch
description: Access and manage OpenSearch/Elasticsearch clusters. Use this skill whenever the user wants to query, search, browse, or manage data in OpenSearch or Elasticsearch — including listing indices, searching documents, viewing mappings, checking cluster health, or performing any data retrieval operations on search engine clusters.
---

# OpenSearch Skill

Connect to OpenSearch (or Elasticsearch) clusters to query, search, and manage data.

## Quick Start

When the user asks to interact with an OpenSearch cluster, follow these steps:

1. **Determine connection details** — Ask the user for host, port, credentials if not already known
2. **Use the helper script** — Run `scripts/opensearch_helper.py` for common operations
3. **Present results** — Format and display results clearly

## Connection Configuration

The helper script accepts connection via environment variables or CLI arguments:

```bash
# Via environment variables (preferred for security)
export OPENSEARCH_HOST="https://your-cluster.example.com"
export OPENSEARCH_PORT="9200"
export OPENSEARCH_USER="admin"
export OPENSEARCH_PASS="your-password"

# Then run commands
python scripts/opensearch_helper.py --action list-indices
```

Or pass directly via CLI:

```bash
python scripts/opensearch_helper.py \
  --host https://your-cluster.example.com \
  --port 9200 \
  --user admin \
  --pass your-password \
  --action list-indices
```

## Supported Actions

### 1. List Indices

```bash
python scripts/opensearch_helper.py --action list-indices
python scripts/opensearch_helper.py --action list-indices --pattern "logs-*"  # glob filter
```

### 2. Get Index Mapping

```bash
python scripts/opensearch_helper.py --action get-mapping --index my-index
```

### 3. Search Documents

```bash
# Simple match-all query (first 10 docs)
python scripts/opensearch_helper.py --action search --index my-index

# Custom query as JSON string
python scripts/opensearch_helper.py --action search --index my-index \
  --query '{"query": {"match": {"title": "hello"}}, "size": 20}'

# Query from file
python scripts/opensearch_helper.py --action search --index my-index --query-file query.json
```

### 4. Get Document by ID

```bash
python scripts/opensearch_helper.py --action get-doc --index my-index --doc-id "abc123"
```

### 5. Cluster Health

```bash
python scripts/opensearch_helper.py --action cluster-health
```

### 6. Cat APIs (human-readable info)

```bash
python scripts/opensearch_helper.py --action cat --cat-target indices
python scripts/opensearch_helper.py --action cat --cat-target nodes
python scripts/opensearch_helper.py --action cat --cat-target shards
python scripts/opensearch_helper.py --action cat --cat-target health
```

### 7. Count Documents

```bash
python scripts/opensearch_helper.py --action count --index my-index
python scripts/opensearch_helper.py --action count --index my-index \
  --query '{"query": {"term": {"status": "active"}}}'
```

### 8. Index Stats

```bash
python scripts/opensearch_helper.py --action index-stats --index my-index
```

## Writing Custom Queries

For complex queries, write a query JSON file and pass it with `--query-file`:

```json
{
  "query": {
    "bool": {
      "must": [
        {"match": {"title": "search term"}},
        {"range": {"created_at": {"gte": "2025-01-01"}}}
      ],
      "filter": [
        {"term": {"status": "published"}}
      ]
    }
  },
  "size": 50,
  "from": 0,
  "_source": ["title", "created_at", "author"],
  "sort": [{"created_at": "desc"}]
}
```

Then run:
```bash
python scripts/opensearch_helper.py --action search --index my-index --query-file advanced_query.json
```

## Output Formats

The helper script outputs JSON by default. For tabular display of search results, pipe through `jq` or Python's `json.tool`:

```bash
python scripts/opensearch_helper.py --action search --index my-index | python -m json.tool
```

## Direct HTTP Usage (curl)

If `opensearch-py` is not available, use curl directly. **Use single-line JSON format to avoid parsing issues:**

```bash
# List indices
curl -sk -u user:pass "https://host:9200/_cat/indices?v"

# Search with single-line JSON
curl -sk -u user:pass -X POST "https://host:9200/my-index/_search" \
  -H 'Content-Type: application/json' \
  -d '{"query":{"match_all":{}},"size":10}'

# Aggregation example
curl -sk -u user:pass -X POST "https://host:9200/my-index/_search" \
  -H 'Content-Type: application/json' \
  -d '{"size":0,"aggs":{"top_ips":{"terms":{"field":"clientip","size":20}}}}'

# Get mapping
curl -sk -u user:pass "https://host:9200/my-index/_mapping"

# Cluster health
curl -sk -u user:pass "https://host:9200/_cluster/health?pretty"
```

## Troubleshooting

- **Connection refused**: Check host/port, ensure OpenSearch is running and accessible
- **SSL errors**: The helper script and curl examples use `-k` to skip SSL verification by default
- **Auth failures**: Verify username/password, check if the cluster uses a different auth scheme (e.g., token-based)
- **Timeout errors**: Increase timeout with `--timeout 60` (seconds)
- **opensearch-py not installed**: The script will auto-install it via pip, or use the curl fallback above

## Elasticsearch Compatibility

This skill works with both OpenSearch and Elasticsearch (7.x, 8.x). The `opensearch-py` client library is compatible with Elasticsearch 7.x+ clusters.

## Best Practices & Security Recommendations

### Priority Use of Helper Script
**Always prefer the built-in helper script** over direct curl commands:

```bash
# ✅ RECOMMENDED: Use helper script
python3 scripts/opensearch_helper.py --action search --index my-index --query-file query.json

# ⚠️ Fallback: Direct curl with -k to skip SSL verification
curl -sk -u user:pass "https://host:9200/my-index/_search" -H 'Content-Type: application/json' -d '{"query":{...}}'
```

**Why use the helper script:**
1. **Automatic error handling**: Better error messages and JSON parsing
2. **Consistent auth**: Uses environment variables or CLI arguments securely
3. **Full feature support**: All common operations (search, aggregations, indices, health, etc.)

### Connection Safety
- The helper script uses HTTPS by default
- SSL certificate verification is skipped (`-k` flag) for development clusters
- Supports timeout configuration to prevent hanging connections

### Query Management
For complex queries, write JSON files in the workspace and use `--query-file` parameter:
```bash
python3 scripts/opensearch_helper.py --action search --index logs --query-file complex_aggregation.json
```

This approach keeps queries version-controlled and avoids escaping issues with inline JSON.
