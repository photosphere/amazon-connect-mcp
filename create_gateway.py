"""
Create Amazon Connect AgentCore Gateway with one Gateway Target.

This script creates:
1. An AgentCore Gateway with IAM authentication
2. Gateway Target: amazon-connect-search (search tool) -> Lambda

Usage:
    python create_gateway.py                    # Create gateway
    python create_gateway.py cleanup            # Cleanup gateway
"""

import boto3
import json
import time
import os
import sys
from botocore.exceptions import ClientError

# Import tool schemas
from amazon_connect_tools_schema import get_search_tools_json, SEARCH_TOOL_NAMES

# ============================================================================
# Configuration
# ============================================================================

REGION = "us-west-2"
GATEWAY_NAME = "amazon-connect-gateway"

# Gateway Target name (keep it short to avoid long tool name prefixes)
SEARCH_TARGET_NAME = "search"

# Lambda config file path (from lambda deployment)
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
LAMBDA_CONFIG_FILE = os.path.join(SCRIPT_DIR, "..", "lambda", "lambda_config.json")
GATEWAY_CONFIG_FILE = os.path.join(SCRIPT_DIR, "gateway_config.json")


# ============================================================================
# Load Lambda Configuration
# ============================================================================

def load_lambda_config():
    """Load Lambda ARN from lambda_config.json or use default ARN."""
    # Default Lambda ARN (can be overridden by config file)
    default_lambda_arn = "arn:aws:lambda:us-west-2:991727053196:function:AgentCoreLambdaTestFunction"
    
    if not os.path.exists(LAMBDA_CONFIG_FILE):
        print(f"⚠ Lambda config file not found: {LAMBDA_CONFIG_FILE}")
        print(f"  Using default Lambda ARN: {default_lambda_arn}")
        search_arn = default_lambda_arn
    else:
        with open(LAMBDA_CONFIG_FILE, 'r') as f:
            config = json.load(f)
        
        search_arn = config['lambdas']['amazon_connect_search']['arn']
        
        print(f"✓ Loaded Lambda config from: {LAMBDA_CONFIG_FILE}")
    
    print(f"  Search Lambda ARN: {search_arn}")
    
    return search_arn


# ============================================================================
# IAM Role Functions
# ============================================================================

def create_gateway_execution_role(gateway_name: str, region: str, search_lambda_arn: str) -> dict:
    """Create IAM role for Gateway to invoke Lambda function."""
    iam_client = boto3.client('iam')
    role_name = f'agentcore-{gateway_name}-role'
    account_id = boto3.client("sts").get_caller_identity()["Account"]
    
    role_policy = {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Sid": "LambdaInvoke",
                "Effect": "Allow",
                "Action": ["lambda:InvokeFunction"],
                "Resource": [search_lambda_arn]
            },
            {
                "Sid": "BedrockAgentCore",
                "Effect": "Allow",
                "Action": ["bedrock-agentcore:*"],
                "Resource": "*"
            }
        ]
    }
    
    assume_role_policy = {
        "Version": "2012-10-17",
        "Statement": [{
            "Sid": "AssumeRolePolicy",
            "Effect": "Allow",
            "Principal": {"Service": "bedrock-agentcore.amazonaws.com"},
            "Action": "sts:AssumeRole",
            "Condition": {
                "StringEquals": {"aws:SourceAccount": account_id},
                "ArnLike": {"aws:SourceArn": f"arn:aws:bedrock-agentcore:{region}:{account_id}:*"}
            }
        }]
    }
    
    try:
        role_response = iam_client.create_role(
            RoleName=role_name,
            AssumeRolePolicyDocument=json.dumps(assume_role_policy),
            Description=f"Execution role for {gateway_name} AgentCore Gateway"
        )
        print(f"✓ Created IAM role: {role_name}")
        time.sleep(10)
    except ClientError as e:
        if e.response['Error']['Code'] == 'EntityAlreadyExists':
            print(f"⚠ Role already exists: {role_name}")
            iam_client.update_assume_role_policy(
                RoleName=role_name,
                PolicyDocument=json.dumps(assume_role_policy)
            )
            role_response = iam_client.get_role(RoleName=role_name)
        else:
            raise
    
    try:
        iam_client.put_role_policy(
            RoleName=role_name,
            PolicyName="GatewayExecutionPolicy",
            PolicyDocument=json.dumps(role_policy)
        )
        print(f"✓ Attached execution policy to role")
    except Exception as e:
        print(f"⚠ Error attaching policy: {e}")
    
    return role_response


def create_gateway_invoke_role(gateway_name: str, gateway_id: str, region: str) -> dict:
    """Create IAM role for clients to invoke the Gateway."""
    iam_client = boto3.client('iam')
    sts_client = boto3.client('sts')
    
    role_name = f'agentcore-{gateway_name}-invoke-role'
    account_id = sts_client.get_caller_identity()["Account"]
    current_arn = sts_client.get_caller_identity()["Arn"]
    
    # AgentCore Runtime execution role (auto-created by SDK)
    # This allows the Runtime to assume the invoke role
    runtime_role_arn = f"arn:aws:iam::{account_id}:role/AmazonBedrockAgentCoreSDKRuntime-{region}-*"
    
    role_policy = {
        "Version": "2012-10-17",
        "Statement": [{
            "Effect": "Allow",
            "Action": ["bedrock-agentcore:InvokeGateway"],
            "Resource": f"arn:aws:bedrock-agentcore:{region}:{account_id}:gateway/{gateway_id}"
        }]
    }
    
    assume_role_policy = {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Sid": "AssumeRoleByAgentCore",
                "Effect": "Allow",
                "Principal": {"Service": "bedrock-agentcore.amazonaws.com"},
                "Action": "sts:AssumeRole"
            },
            {
                "Sid": "AllowCallerToAssume",
                "Effect": "Allow",
                "Principal": {"AWS": current_arn},
                "Action": "sts:AssumeRole"
            },
            {
                "Sid": "AllowAgentCoreRuntimeToAssume",
                "Effect": "Allow",
                "Principal": {"AWS": f"arn:aws:iam::{account_id}:root"},
                "Action": "sts:AssumeRole",
                "Condition": {
                    "ArnLike": {
                        "aws:PrincipalArn": runtime_role_arn
                    }
                }
            }
        ]
    }
    
    try:
        role_response = iam_client.create_role(
            RoleName=role_name,
            AssumeRolePolicyDocument=json.dumps(assume_role_policy),
            Description=f"Invoke role for {gateway_name} AgentCore Gateway"
        )
        print(f"✓ Created invoke role: {role_name}")
        time.sleep(5)
    except ClientError as e:
        if e.response['Error']['Code'] == 'EntityAlreadyExists':
            print(f"⚠ Invoke role already exists: {role_name}")
            iam_client.update_assume_role_policy(
                RoleName=role_name,
                PolicyDocument=json.dumps(assume_role_policy)
            )
            role_response = iam_client.get_role(RoleName=role_name)
        else:
            raise
    
    try:
        iam_client.put_role_policy(
            RoleName=role_name,
            PolicyName="GatewayInvokePolicy",
            PolicyDocument=json.dumps(role_policy)
        )
        print(f"✓ Attached invoke policy to role")
    except Exception as e:
        print(f"⚠ Error attaching policy: {e}")
    
    return role_response


# ============================================================================
# Gateway Functions
# ============================================================================

def create_gateway(gateway_client, gateway_name: str, role_arn: str) -> dict:
    """Create AgentCore Gateway with IAM authentication."""
    try:
        response = gateway_client.create_gateway(
            name=gateway_name,
            protocolType="MCP",
            roleArn=role_arn,
            authorizerType="AWS_IAM"
        )
        print(f"✓ Created Gateway: {gateway_name}")
        print(f"  Gateway ID: {response['gatewayId']}")
        return response
    except ClientError as e:
        if e.response['Error']['Code'] == 'ConflictException':
            print(f"⚠ Gateway already exists: {gateway_name}")
            list_response = gateway_client.list_gateways(maxResults=100)
            for gw in list_response.get('items', []):
                if gw['name'] == gateway_name:
                    print(f"  Found existing Gateway ID: {gw['gatewayId']}")
                    return {'gatewayId': gw['gatewayId'], 'name': gateway_name}
            raise
        else:
            raise


def wait_for_gateway_ready(gateway_client, gateway_id: str, max_wait: int = 300):
    """Wait for gateway to become ready."""
    print(f"Waiting for Gateway to become ready...")
    start_time = time.time()
    
    while time.time() - start_time < max_wait:
        response = gateway_client.get_gateway(gatewayIdentifier=gateway_id)
        status = response.get('status', 'UNKNOWN')
        
        if status == 'READY':
            print(f"✓ Gateway is ready!")
            return response
        elif status in ['FAILED', 'DELETED']:
            raise Exception(f"Gateway failed with status: {status}")
        
        print(f"  Status: {status}, waiting...")
        time.sleep(10)
    
    raise TimeoutError(f"Gateway did not become ready within {max_wait} seconds")


def create_gateway_target(gateway_client, gateway_id: str, target_name: str, 
                         lambda_arn: str, tools: list, role_arn: str) -> dict:
    """Create a Gateway Target with specified tools."""
    
    def clean_schema(schema):
        """Remove unsupported fields from JSON Schema for Gateway API."""
        if not isinstance(schema, dict):
            return schema
        
        allowed_keys = {'type', 'properties', 'required', 'items', 'description'}
        cleaned = {}
        
        for key, value in schema.items():
            if key in allowed_keys:
                if key == 'properties' and isinstance(value, dict):
                    cleaned[key] = {
                        prop_name: clean_schema(prop_value) 
                        for prop_name, prop_value in value.items()
                    }
                elif key == 'items' and isinstance(value, dict):
                    cleaned[key] = clean_schema(value)
                else:
                    cleaned[key] = value
        
        return cleaned
    
    tool_schema_list = []
    for tool in tools:
        cleaned_input_schema = clean_schema(tool["inputSchema"])
        tool_schema_list.append({
            "name": tool["name"],
            "description": tool["description"],
            "inputSchema": cleaned_input_schema
        })
    
    try:
        response = gateway_client.create_gateway_target(
            gatewayIdentifier=gateway_id,
            name=target_name,
            description=f"Lambda target for {target_name}",
            targetConfiguration={
                "mcp": {
                    "lambda": {
                        "lambdaArn": lambda_arn,
                        "toolSchema": {
                            "inlinePayload": tool_schema_list
                        }
                    }
                }
            },
            credentialProviderConfigurations=[
                {"credentialProviderType": "GATEWAY_IAM_ROLE"}
            ]
        )
        print(f"✓ Created Gateway Target: {target_name}")
        print(f"  Target ID: {response['targetId']}")
        print(f"  Lambda ARN: {lambda_arn}")
        print(f"  Tools count: {len(tools)}")
        return response
    except ClientError as e:
        if e.response['Error']['Code'] == 'ConflictException':
            print(f"⚠ Gateway Target already exists: {target_name}")
            list_response = gateway_client.list_gateway_targets(
                gatewayIdentifier=gateway_id,
                maxResults=100
            )
            for target in list_response.get('items', []):
                if target['name'] == target_name:
                    print(f"  Found existing Target ID: {target['targetId']}")
                    return {'targetId': target['targetId'], 'name': target_name}
            raise
        else:
            raise


def wait_for_target_ready(gateway_client, gateway_id: str, target_id: str, max_wait: int = 300):
    """Wait for gateway target to become ready."""
    print(f"Waiting for Target {target_id} to become ready...")
    start_time = time.time()
    
    while time.time() - start_time < max_wait:
        response = gateway_client.get_gateway_target(
            gatewayIdentifier=gateway_id,
            targetId=target_id
        )
        status = response.get('status', 'UNKNOWN')
        
        if status == 'READY':
            print(f"✓ Target is ready!")
            return response
        elif status in ['FAILED', 'DELETED']:
            raise Exception(f"Target failed with status: {status}")
        
        print(f"  Status: {status}, waiting...")
        time.sleep(10)
    
    raise TimeoutError(f"Target did not become ready within {max_wait} seconds")


# ============================================================================
# Main Setup Function
# ============================================================================

def setup_gateway():
    """Main function to set up the complete Amazon Connect Gateway infrastructure."""
    print("=" * 80)
    print("Amazon Connect AgentCore Gateway Setup")
    print("=" * 80)
    
    # Load Lambda config
    print("\n[Step 0/4] Loading Lambda Configuration...")
    search_lambda_arn = load_lambda_config()
    
    # Initialize clients
    gateway_client = boto3.client('bedrock-agentcore-control', region_name=REGION)
    account_id = boto3.client("sts").get_caller_identity()["Account"]
    
    # Step 1: Create Gateway Execution Role
    print("\n[Step 1/4] Creating Gateway Execution Role...")
    exec_role = create_gateway_execution_role(GATEWAY_NAME, REGION, search_lambda_arn)
    exec_role_arn = exec_role['Role']['Arn']
    print(f"  Role ARN: {exec_role_arn}")
    
    # Step 2: Create Gateway
    print("\n[Step 2/4] Creating AgentCore Gateway...")
    gateway_response = create_gateway(gateway_client, GATEWAY_NAME, exec_role_arn)
    gateway_id = gateway_response['gatewayId']
    
    # Step 3: Wait for Gateway to be ready
    print("\n[Step 3/4] Waiting for Gateway to be ready...")
    gateway_info = wait_for_gateway_ready(gateway_client, gateway_id)
    gateway_url = gateway_info.get('gatewayUrl', 'N/A')
    
    # Step 4: Create Search Target
    print("\n[Step 4/4] Creating Search Target...")
    search_tools = get_search_tools_json()
    search_target = create_gateway_target(
        gateway_client, gateway_id, SEARCH_TARGET_NAME,
        search_lambda_arn, search_tools, exec_role_arn
    )
    search_target_id = search_target['targetId']
    wait_for_target_ready(gateway_client, gateway_id, search_target_id)
    
    # Create Gateway Invoke Role
    print("\nCreating Gateway Invoke Role...")
    invoke_role = create_gateway_invoke_role(GATEWAY_NAME, gateway_id, REGION)
    invoke_role_arn = invoke_role['Role']['Arn']
    print(f"  Invoke Role ARN: {invoke_role_arn}")
    
    # Build config
    config = {
        "gateway_id": gateway_id,
        "gateway_name": GATEWAY_NAME,
        "gateway_url": gateway_url,
        "region": REGION,
        "account_id": account_id,
        "execution_role_arn": exec_role_arn,
        "invoke_role_arn": invoke_role_arn,
        "targets": {
            "search": {
                "target_id": search_target_id,
                "target_name": SEARCH_TARGET_NAME,
                "lambda_arn": search_lambda_arn,
                "tools_count": len(search_tools),
                "tool_names": SEARCH_TOOL_NAMES
            }
        }
    }
    
    # Summary
    print("\n" + "=" * 80)
    print("Setup Complete!")
    print("=" * 80)
    print(f"\nGateway ID: {gateway_id}")
    print(f"Gateway URL: {gateway_url}")
    print(f"Region: {REGION}")
    print(f"\nSearch Target:")
    print(f"  Target ID: {search_target_id}")
    print(f"  Tools: {len(search_tools)}")
    print(f"\nInvoke Role ARN: {invoke_role_arn}")
    print(f"\nTotal Tools: {len(search_tools)}")
    
    # Save configuration
    with open(GATEWAY_CONFIG_FILE, 'w') as f:
        json.dump(config, f, indent=2)
    print(f"\n✓ Configuration saved to: {GATEWAY_CONFIG_FILE}")
    
    return config


# ============================================================================
# Cleanup Function
# ============================================================================

def cleanup_gateway(gateway_id: str = None):
    """Clean up the Amazon Connect Gateway and associated resources."""
    print("=" * 80)
    print("Amazon Connect AgentCore Gateway Cleanup")
    print("=" * 80)
    
    gateway_client = boto3.client('bedrock-agentcore-control', region_name=REGION)
    iam_client = boto3.client('iam')
    
    # Find gateway if ID not provided
    if gateway_id is None:
        list_response = gateway_client.list_gateways(maxResults=100)
        for gw in list_response.get('items', []):
            if gw['name'] == GATEWAY_NAME:
                gateway_id = gw['gatewayId']
                break
    
    if gateway_id:
        # Delete all targets first
        print("\n[Step 1/3] Deleting Gateway Targets...")
        try:
            list_targets = gateway_client.list_gateway_targets(
                gatewayIdentifier=gateway_id,
                maxResults=100
            )
            for target in list_targets.get('items', []):
                print(f"  Deleting target: {target['name']}")
                gateway_client.delete_gateway_target(
                    gatewayIdentifier=gateway_id,
                    targetId=target['targetId']
                )
                time.sleep(5)
        except Exception as e:
            print(f"  Error deleting targets: {e}")
        
        # Delete gateway
        print("\n[Step 2/3] Deleting Gateway...")
        try:
            gateway_client.delete_gateway(gatewayIdentifier=gateway_id)
            print(f"  ✓ Deleted gateway: {gateway_id}")
        except Exception as e:
            print(f"  Error deleting gateway: {e}")
    
    # Delete IAM roles
    print("\n[Step 3/3] Deleting IAM Roles...")
    role_names = [
        f'agentcore-{GATEWAY_NAME}-role',
        f'agentcore-{GATEWAY_NAME}-invoke-role'
    ]
    
    for role_name in role_names:
        try:
            attached = iam_client.list_attached_role_policies(RoleName=role_name)
            for policy in attached.get('AttachedPolicies', []):
                iam_client.detach_role_policy(RoleName=role_name, PolicyArn=policy['PolicyArn'])
            
            inline = iam_client.list_role_policies(RoleName=role_name)
            for policy_name in inline.get('PolicyNames', []):
                iam_client.delete_role_policy(RoleName=role_name, PolicyName=policy_name)
            
            iam_client.delete_role(RoleName=role_name)
            print(f"  ✓ Deleted role: {role_name}")
        except ClientError as e:
            if e.response['Error']['Code'] != 'NoSuchEntity':
                print(f"  Error deleting role {role_name}: {e}")
    
    # Remove config file
    if os.path.exists(GATEWAY_CONFIG_FILE):
        os.remove(GATEWAY_CONFIG_FILE)
        print(f"\n✓ Removed config file: {GATEWAY_CONFIG_FILE}")
    
    print("\n✓ Cleanup complete!")


# ============================================================================
# Entry Point
# ============================================================================

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "cleanup":
        gateway_id = sys.argv[2] if len(sys.argv) > 2 else None
        cleanup_gateway(gateway_id)
    else:
        config = setup_gateway()

