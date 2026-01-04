"""
Test Amazon Connect AgentCore Gateway.

This script demonstrates how to:
1. Authenticate with the Gateway using AWS IAM (SigV4) or OAuth2
2. List available tools from the Gateway
3. Call tools through the Gateway

Usage:
    python run_agent.py list                    # List all available tools
    python run_agent.py call <tool_name>        # Call a specific tool
    
Prerequisites:
    - Gateway must be created first: python create_gateway.py
    - AWS credentials configured (via AWS CLI, environment variables, or IAM role)
    
Authentication Methods:
    1. AWS IAM (default) - Uses boto3 and AWS credentials
    2. OAuth2 - Set CLIENT_ID, CLIENT_SECRET, TOKEN_URL environment variables

Examples:
    # List all available tools
    python run_agent.py list
    
    # Call query_order tool with order ID
    python run_agent.py call query_order '{"order_id":"12345"}'
    
    # Tool names can be used with or without target prefix
    python run_agent.py call search___query_order '{"order_id":"12345"}'
"""

import requests
import json
import os
import sys
from typing import Dict, Any, Optional
import boto3
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest

# ============================================================================
# Configuration
# ============================================================================

GATEWAY_CONFIG_FILE = "gateway_config.json"

# Authentication mode: 'iam' or 'oauth2'
AUTH_MODE = os.environ.get("AUTH_MODE", "iam")

# OAuth2 credentials (only needed if AUTH_MODE=oauth2)
CLIENT_ID = os.environ.get("CLIENT_ID", "")
CLIENT_SECRET = os.environ.get("CLIENT_SECRET", "")
TOKEN_URL = os.environ.get("TOKEN_URL", "")


# ============================================================================
# Gateway Configuration
# ============================================================================

def load_gateway_config() -> Dict[str, Any]:
    """Load gateway configuration from gateway_config.json."""
    if not os.path.exists(GATEWAY_CONFIG_FILE):
        print(f"❌ Gateway config file not found: {GATEWAY_CONFIG_FILE}")
        print("   Please run gateway creation first: python create_gateway.py")
        sys.exit(1)
    
    with open(GATEWAY_CONFIG_FILE, 'r') as f:
        config = json.load(f)
    
    print(f"✓ Loaded gateway config from: {GATEWAY_CONFIG_FILE}")
    print(f"  Gateway ID: {config['gateway_id']}")
    print(f"  Gateway URL: {config['gateway_url']}")
    
    return config


# ============================================================================
# Authentication
# ============================================================================

def get_aws_sigv4_headers(url: str, method: str, body: str, region: str, service: str = 'bedrock-agentcore') -> Dict[str, str]:
    """
    Generate AWS SigV4 signed headers for the request.
    
    Args:
        url: Request URL
        method: HTTP method (POST, GET, etc.)
        body: Request body
        region: AWS region
        service: AWS service name
        
    Returns:
        Dictionary of headers including Authorization
    """
    # Get AWS credentials
    session = boto3.Session()
    credentials = session.get_credentials()
    
    if credentials is None:
        print("❌ AWS credentials not found")
        print("   Please configure AWS credentials using one of:")
        print("   - AWS CLI: aws configure")
        print("   - Environment variables: AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY")
        print("   - IAM role (if running on EC2/Lambda)")
        sys.exit(1)
    
    # Create AWS request
    request = AWSRequest(method=method, url=url, data=body, headers={
        'Content-Type': 'application/json'
    })
    
    # Sign the request
    SigV4Auth(credentials, service, region).add_auth(request)
    
    return dict(request.headers)


def fetch_access_token(client_id: str, client_secret: str, token_url: str) -> str:
    """
    Fetch OAuth2 access token using client credentials grant.
    
    Args:
        client_id: OAuth2 client ID
        client_secret: OAuth2 client secret
        token_url: Token endpoint URL
        
    Returns:
        Access token string
    """
    print("\n[Auth] Fetching OAuth2 access token...")
    
    response = requests.post(
        token_url,
        data=f"grant_type=client_credentials&client_id={client_id}&client_secret={client_secret}",
        headers={'Content-Type': 'application/x-www-form-urlencoded'}
    )
    
    if response.status_code != 200:
        print(f"❌ Failed to fetch access token: {response.status_code}")
        print(f"   Response: {response.text}")
        sys.exit(1)
    
    token_data = response.json()
    access_token = token_data['access_token']
    
    print(f"✓ Access token obtained")
    print(f"  Token type: {token_data.get('token_type', 'Bearer')}")
    print(f"  Expires in: {token_data.get('expires_in', 'N/A')} seconds")
    
    return access_token


# ============================================================================
# Gateway MCP Protocol Functions
# ============================================================================

def list_tools(gateway_url: str, region: str, access_token: Optional[str] = None) -> Dict[str, Any]:
    """
    List all available tools from the Gateway.
    
    Args:
        gateway_url: Gateway MCP endpoint URL
        region: AWS region
        access_token: OAuth2 access token (optional, for OAuth2 auth)
        
    Returns:
        JSON-RPC response with tools list
    """
    print("\n[Gateway] Listing available tools...")
    
    payload = {
        "jsonrpc": "2.0",
        "id": "list-tools-request",
        "method": "tools/list"
    }
    
    body = json.dumps(payload)
    
    # Choose authentication method
    if AUTH_MODE == "iam":
        print("  Using AWS IAM (SigV4) authentication")
        headers = get_aws_sigv4_headers(gateway_url, "POST", body, region)
    else:
        print("  Using OAuth2 Bearer token authentication")
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {access_token}"
        }
    
    response = requests.post(gateway_url, headers=headers, data=body)
    
    if response.status_code != 200:
        print(f"❌ Failed to list tools: {response.status_code}")
        print(f"   Response: {response.text}")
        sys.exit(1)
    
    result = response.json()
    
    if 'error' in result:
        print(f"❌ Gateway error: {result['error']}")
        sys.exit(1)
    
    tools = result.get('result', {}).get('tools', [])
    print(f"✓ Found {len(tools)} tools")
    
    return result


def call_tool(gateway_url: str, region: str, tool_name: str, 
              arguments: Optional[Dict[str, Any]] = None,
              access_token: Optional[str] = None) -> Dict[str, Any]:
    """
    Call a specific tool through the Gateway.
    
    Args:
        gateway_url: Gateway MCP endpoint URL
        region: AWS region
        tool_name: Name of the tool to call (with or without target prefix)
        arguments: Tool arguments (optional)
        access_token: OAuth2 access token (optional, for OAuth2 auth)
        
    Returns:
        JSON-RPC response with tool result
    """
    # First, list tools to find the actual tool name with prefix
    tools_response = list_tools(gateway_url, region, access_token)
    tools = tools_response.get('result', {}).get('tools', [])
    
    # Try to find the tool by exact match or by suffix match
    actual_tool_name = None
    for tool in tools:
        if tool['name'] == tool_name:
            # Exact match
            actual_tool_name = tool_name
            break
        elif tool['name'].endswith(f"___{tool_name}"):
            # Match by suffix (without target prefix)
            actual_tool_name = tool['name']
            print(f"  Resolved tool name: {tool_name} -> {actual_tool_name}")
            break
    
    if not actual_tool_name:
        print(f"❌ Tool not found: {tool_name}")
        print(f"   Available tools:")
        for tool in tools:
            print(f"     - {tool['name']}")
        sys.exit(1)
    
    print(f"\n[Gateway] Calling tool: {actual_tool_name}")
    if arguments:
        print(f"  Arguments: {json.dumps(arguments, indent=2)}")
    
    payload = {
        "jsonrpc": "2.0",
        "id": f"call-{actual_tool_name}",
        "method": "tools/call",
        "params": {
            "name": actual_tool_name,
            "arguments": arguments or {}
        }
    }
    
    body = json.dumps(payload)
    
    # Choose authentication method
    if AUTH_MODE == "iam":
        headers = get_aws_sigv4_headers(gateway_url, "POST", body, region)
    else:
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {access_token}"
        }
    
    response = requests.post(gateway_url, headers=headers, data=body)
    
    if response.status_code != 200:
        print(f"❌ Failed to call tool: {response.status_code}")
        print(f"   Response: {response.text}")
        sys.exit(1)
    
    result = response.json()
    
    if 'error' in result:
        print(f"❌ Tool call error: {result['error']}")
        sys.exit(1)
    
    print(f"✓ Tool call successful")
    
    return result


# ============================================================================
# Display Functions
# ============================================================================

def display_tools(tools_response: Dict[str, Any]):
    """Display tools in a readable format."""
    tools = tools_response.get('result', {}).get('tools', [])
    
    print("\n" + "=" * 80)
    print(f"Available Tools ({len(tools)})")
    print("=" * 80)
    
    for i, tool in enumerate(tools, 1):
        print(f"\n{i}. {tool['name']}")
        print(f"   Description: {tool.get('description', 'N/A')}")
        
        input_schema = tool.get('inputSchema', {})
        properties = input_schema.get('properties', {})
        required = input_schema.get('required', [])
        
        if properties:
            print(f"   Parameters:")
            for param_name, param_info in properties.items():
                param_type = param_info.get('type', 'unknown')
                param_desc = param_info.get('description', '')
                is_required = ' (required)' if param_name in required else ' (optional)'
                print(f"     - {param_name}: {param_type}{is_required}")
                if param_desc:
                    print(f"       {param_desc}")


def display_tool_result(result: Dict[str, Any]):
    """Display tool call result in a readable format."""
    print("\n" + "=" * 80)
    print("Tool Call Result")
    print("=" * 80)
    
    tool_result = result.get('result', {})
    
    print(f"\nRequest ID: {result.get('id', 'N/A')}")
    print(f"\nResult:")
    print(json.dumps(tool_result, indent=2))


# ============================================================================
# Main Functions
# ============================================================================

def test_list_tools():
    """Test listing tools from the Gateway."""
    # Load gateway config
    config = load_gateway_config()
    gateway_url = config['gateway_url']
    region = config['region']
    
    print(f"\n[Auth] Using authentication mode: {AUTH_MODE}")
    
    access_token = None
    
    # Handle authentication based on mode
    if AUTH_MODE == "oauth2":
        if not CLIENT_ID or not CLIENT_SECRET or not TOKEN_URL:
            print("\n❌ Error: OAuth2 credentials not configured")
            print("  Please set environment variables:")
            print("    export AUTH_MODE='oauth2'")
            print("    export CLIENT_ID='your-client-id'")
            print("    export CLIENT_SECRET='your-client-secret'")
            print("    export TOKEN_URL='your-token-endpoint'")
            sys.exit(1)
        
        # Fetch access token
        access_token = fetch_access_token(CLIENT_ID, CLIENT_SECRET, TOKEN_URL)
    else:
        # IAM mode - credentials will be fetched by boto3
        print("  AWS credentials will be used from your environment")
    
    # List tools
    tools_response = list_tools(gateway_url, region, access_token)
    
    # Display tools
    display_tools(tools_response)


def test_call_tool(tool_name: str, arguments: Optional[Dict[str, Any]] = None):
    """Test calling a specific tool."""
    # Load gateway config
    config = load_gateway_config()
    gateway_url = config['gateway_url']
    region = config['region']
    
    print(f"\n[Auth] Using authentication mode: {AUTH_MODE}")
    
    access_token = None
    
    # Handle authentication based on mode
    if AUTH_MODE == "oauth2":
        if not CLIENT_ID or not CLIENT_SECRET or not TOKEN_URL:
            print("\n❌ Error: OAuth2 credentials not configured")
            print("  Please set environment variables:")
            print("    export AUTH_MODE='oauth2'")
            print("    export CLIENT_ID='your-client-id'")
            print("    export CLIENT_SECRET='your-client-secret'")
            print("    export TOKEN_URL='your-token-endpoint'")
            sys.exit(1)
        
        # Fetch access token
        access_token = fetch_access_token(CLIENT_ID, CLIENT_SECRET, TOKEN_URL)
    else:
        # IAM mode - credentials will be fetched by boto3
        print("  AWS credentials will be used from your environment")
    
    # Call tool
    result = call_tool(gateway_url, region, tool_name, arguments, access_token)
    
    # Display result
    display_tool_result(result)


def show_usage():
    """Show usage information."""
    print("\nUsage:")
    print("  python run_agent.py list                    # List all available tools")
    print("  python run_agent.py call <tool_name>        # Call a specific tool")
    print("  python run_agent.py call <tool_name> '{\"arg\":\"value\"}'  # Call with arguments")
    print("\nExamples:")
    print("  # List all tools")
    print("  python run_agent.py list")
    print("")
    print("  # Call query_order tool (without target prefix)")
    print("  python run_agent.py call query_order '{\"order_id\":\"12345\"}'")
    print("")
    print("  # Call with full tool name (with target prefix)")
    print("  python run_agent.py call search___query_order '{\"order_id\":\"12345\"}'")
    print("\nAuthentication:")
    print("  Default: AWS IAM (uses your AWS credentials)")
    print("  - Configure with: aws configure")
    print("  - Or set: AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY")
    print("\n  OAuth2 mode (optional):")
    print("  - Set AUTH_MODE=oauth2")
    print("  - Set CLIENT_ID, CLIENT_SECRET, TOKEN_URL")


# ============================================================================
# Entry Point
# ============================================================================

if __name__ == "__main__":
    if len(sys.argv) < 2:
        show_usage()
        sys.exit(1)
    
    command = sys.argv[1].lower()
    
    if command == "list":
        test_list_tools()
    
    elif command == "call":
        if len(sys.argv) < 3:
            print("❌ Error: Tool name required")
            show_usage()
            sys.exit(1)
        
        tool_name = sys.argv[2]
        arguments = None
        
        if len(sys.argv) >= 4:
            try:
                arguments = json.loads(sys.argv[3])
            except json.JSONDecodeError as e:
                print(f"❌ Error: Invalid JSON arguments: {e}")
                sys.exit(1)
        
        test_call_tool(tool_name, arguments)
    
    else:
        print(f"❌ Error: Unknown command: {command}")
        show_usage()
        sys.exit(1)
