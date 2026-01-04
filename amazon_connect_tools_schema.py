"""
Amazon Connect Tools Schema

Provides tool schemas for search operations.
"""

import json
import os

# Tool names
SEARCH_TOOL_NAMES = ["query_order"]

def get_search_tools_json():
    """Get search tools schema (order query tool)."""
    return [
        {
            "name": "query_order",
            "description": "Query order information by order ID",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "order_id": {
                        "type": "string",
                        "description": "The order ID to query"
                    }
                },
                "required": ["order_id"]
            }
        }
    ]
