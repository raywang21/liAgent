#!/usr/bin/env python3
"""
OpenSearch/Elasticsearch helper script for common operations.
Uses curl as the HTTP client — no external Python packages required.
Supports: list-indices, get-mapping, search, get-doc, cluster-health, cat, count, index-stats
"""

import argparse
import json
import os
import sys
import subprocess


def resolve_host(args):
    """Resolve host, port, and auth from args/env.

    Port is extracted from the end of OPENSEARCH_HOST if present,
    otherwise defaults to 9200. OPENSEARCH_PORT is ignored.
    """
    raw = args.host or os.environ.get("OPENSEARCH_HOST", "https://localhost")
    user = args.user or os.environ.get("OPENSEARCH_USER")
    password = args.passwd or os.environ.get("OPENSEARCH_PASS")
    verify_ssl = False  # Default to skip SSL verification for development clusters
    if os.environ.get("OPENSEARCH_VERIFY_SSL", "").lower() == "false":
        verify_ssl = False

    import re

    # Ensure proper protocol prefix
    if not raw.startswith("http"):
        raw = "https://" + raw

    # Extract port from end of host (e.g. https://localhost:9200 → host=https://localhost, port=9200)
    # If no port in host, default to 9200
    m = re.match(r"^(.+?):(\d+)$", raw)
    if m:
        host = m.group(1)
        port = m.group(2)
    else:
        host = raw
        port = "9200"

    base_url = f"{host}:{port}"
    return base_url, user, password, verify_ssl


def curl_request(base_url, path, user, password, verify_ssl, method="GET", data=None, timeout=30):
    """Execute a curl request and return parsed JSON."""
    url = f"{base_url}{path}"
    cmd = ["curl", "-s", "-X", method, url, "-k" if not verify_ssl else "",
           "--connect-timeout", str(timeout), "--max-time", str(timeout)]

    # Remove empty strings
    cmd = [c for c in cmd if c]

    if user and password:
        cmd.extend(["-u", f"{user}:{password}"])

    if data:
        cmd.extend(["-H", "Content-Type: application/json", "-d", json.dumps(data) if isinstance(data, dict) else data])

    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        print(f"Error: curl failed with exit code {result.returncode}", file=sys.stderr)
        if result.stderr:
            print(result.stderr, file=sys.stderr)
        sys.exit(1)

    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError:
        # Cat APIs with ?v return plain text
        print(result.stdout)
        sys.exit(0)


def action_list_indices(base_url, user, password, verify_ssl, args):
    """List all indices, optionally filtered by pattern."""
    pattern = args.pattern or "*"
    path = f"/_cat/indices/{pattern}?format=json&h=index,health,status,docs.count,store.size"
    result = curl_request(base_url, path, user, password, verify_ssl)
    print(json.dumps(result, indent=2, ensure_ascii=False))


def action_get_mapping(base_url, user, password, verify_ssl, args):
    """Get mapping for a specific index."""
    if not args.index:
        print("Error: --index is required for get-mapping", file=sys.stderr)
        sys.exit(1)
    result = curl_request(base_url, f"/{args.index}/_mapping", user, password, verify_ssl)
    print(json.dumps(result, indent=2, ensure_ascii=False))


def action_search(base_url, user, password, verify_ssl, args):
    """Search documents in an index."""
    if not args.index:
        print("Error: --index is required for search", file=sys.stderr)
        sys.exit(1)

    body = {"query": {"match_all": {}}, "size": 100}

    # Helper: try JSON first, fall back to Python dict repr (single-quote compat)
    def parse_query(raw):
        if not raw:
            return None
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            # LLM sometimes emits Python dict repr: {'match_all': {}}
            import ast
            try:
                return ast.literal_eval(raw)
            except Exception:
                print(f"Error: failed to parse query: {raw}", file=sys.stderr)
                sys.exit(1)

    if args.query:
        body = parse_query(args.query) or body
    elif getattr(args, "body_alias", None):
        body = parse_query(args.body_alias) or body
    elif args.query_file:
        with open(args.query_file, "r", encoding="utf-8") as f:
            body = json.load(f)

    # Ensure body has a "query" wrapper (OpenSearch requires it).
    # Strategy:
    # - If body already has "query" key → leave as-is
    # - If body has ONLY top-level pagination/agg keys (size/from/_source/aggs/etc)
    #   with NO query-like keys → wrap entire body as the query
    # - Otherwise (bare query expression like {"match_all":{}}) → wrap in {"query": ...}
    if "query" not in body:
        top_level_params = {"size", "from", "_source", "_source_includes", "_source_excludes",
                            "aggs", "aggregations", "sort", "highlight", "suggest",
                            "track_total_hits", "search_after", "preference", "routing"}
        top_keys = set(body.keys())
        if top_keys <= top_level_params:
            # No query clause keys → treat entire body as the query expression
            body = {"query": body}
        # else: has query clause keys mixed with or without top-level keys
        # pass as-is (OpenSearch will return clear error if query is truly missing)

    # Merge --size from CLI arg if provided (LLM sometimes passes size as separate kwarg)
    if getattr(args, "size", None) is not None:
        body["size"] = args.size

    result = curl_request(base_url, f"/{args.index}/_search", user, password, verify_ssl, method="POST", data=body)
    print(json.dumps(result, indent=2, ensure_ascii=False))


def action_get_doc(base_url, user, password, verify_ssl, args):
    """Get a specific document by ID."""
    if not args.index or not args.doc_id:
        print("Error: --index and --doc-id are required for get-doc", file=sys.stderr)
        sys.exit(1)
    result = curl_request(base_url, f"/{args.index}/_doc/{args.doc_id}", user, password, verify_ssl)
    print(json.dumps(result, indent=2, ensure_ascii=False))


def action_cluster_health(base_url, user, password, verify_ssl, args):
    """Get cluster health."""
    result = curl_request(base_url, "/_cluster/health", user, password, verify_ssl)
    print(json.dumps(result, indent=2, ensure_ascii=False))


def action_cat(base_url, user, password, verify_ssl, args):
    """Execute cat API."""
    target = args.cat_target or "indices"
    valid_targets = {"indices", "nodes", "shards", "health", "segments", "plugins", "thread_pool"}
    if target not in valid_targets:
        print(f"Error: Unknown cat target '{target}'. Use: {', '.join(sorted(valid_targets))}", file=sys.stderr)
        sys.exit(1)
    result = curl_request(base_url, f"/_cat/{target}?format=json", user, password, verify_ssl)
    print(json.dumps(result, indent=2, ensure_ascii=False))


def action_count(base_url, user, password, verify_ssl, args):
    """Count documents in an index."""
    if not args.index:
        print("Error: --index is required for count", file=sys.stderr)
        sys.exit(1)

    body = None
    if args.query:
        body = json.loads(args.query)
    elif getattr(args, "body_alias", None):
        body = json.loads(args.body_alias)
    elif args.query_file:
        with open(args.query_file, "r", encoding="utf-8") as f:
            body = json.load(f)

    if body is None:
        # parse_query helper not in scope here, do inline
        pass  # keep body=None for count without query

    if body:
        result = curl_request(base_url, f"/{args.index}/_count", user, password, verify_ssl, method="POST", data=body)
    else:
        result = curl_request(base_url, f"/{args.index}/_count", user, password, verify_ssl)
    print(json.dumps(result, indent=2, ensure_ascii=False))


def action_index_stats(base_url, user, password, verify_ssl, args):
    """Get stats for an index."""
    if not args.index:
        print("Error: --index is required for index-stats", file=sys.stderr)
        sys.exit(1)
    result = curl_request(base_url, f"/{args.index}/_stats", user, password, verify_ssl)
    print(json.dumps(result, indent=2, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description="OpenSearch/Elasticsearch helper (curl-based)")
    parser.add_argument("--host", help="OpenSearch host URL (e.g., https://localhost)")
    parser.add_argument("--port", help="OpenSearch port (default: 9200)")
    parser.add_argument("--user", help="Username for authentication")
    parser.add_argument("--pass", dest="passwd", help="Password for authentication")
    parser.add_argument("--no-verify-ssl", action="store_true", help="Disable SSL certificate verification")
    parser.add_argument("--timeout", type=int, help="Request timeout in seconds")

    parser.add_argument("--action", required=True, choices=[
        "list-indices", "get-mapping", "search", "get-doc",
        "cluster-health", "cat", "count", "index-stats"
    ], help="Action to perform")

    parser.add_argument("--index", help="Target index name")
    parser.add_argument("--pattern", help="Index name pattern for list-indices (e.g., 'logs-*')")
    parser.add_argument("--query", help="Query JSON string (or full body with size, sort, etc.)")
    parser.add_argument("--body", dest="body_alias", help="Alias for --query (accepted for compatibility)")
    parser.add_argument("--query-file", help="Path to query JSON file")
    parser.add_argument("--doc-id", help="Document ID for get-doc")
    parser.add_argument("--cat-target", help="Target for cat API (indices, nodes, shards, health, segments, plugins, thread_pool)")
    parser.add_argument("--size", type=int, help="Number of results (merged into body if --query is also provided)")

    args = parser.parse_args()
    base_url, user, password, verify_ssl = resolve_host(args)

    actions = {
        "list-indices": action_list_indices,
        "get-mapping": action_get_mapping,
        "search": action_search,
        "get-doc": action_get_doc,
        "cluster-health": action_cluster_health,
        "cat": action_cat,
        "count": action_count,
        "index-stats": action_index_stats,
    }

    actions[args.action](base_url, user, password, verify_ssl, args)


if __name__ == "__main__":
    main()
