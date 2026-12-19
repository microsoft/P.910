#!/bin/bash
# ---------------------------------------------------------------------------------------------
#  Copyright (c) Microsoft Corporation. All rights reserved.
#  Licensed under the MIT License. See License.txt in the project root for license information.
# ---------------------------------------------------------------------------------------------

set -e

# Determine OS type
OS=""
if [[ "$OSTYPE" == "linux-gnu"* ]]; then
    OS="linux"
elif [[ "$OSTYPE" == "darwin"* ]]; then
    OS="macos"
else
    echo "Unsupported operating system: $OSTYPE"
    exit 1
fi

echo "Detected OS: $OS"
echo "Installing dependencies..."

# Install yq (YAML processor)
if ! command -v yq &> /dev/null; then
    echo "Installing yq..."
    if [[ "$OS" == "linux" ]]; then
        if command -v apt-get &> /dev/null; then
            sudo apt-get update
            sudo apt-get install -y yq
        elif command -v yum &> /dev/null; then
            sudo yum install -y yq
        else
            # Manual installation for other Linux distros
            VERSION="v4.35.1"
            BINARY="yq_linux_amd64"
            sudo wget "https://github.com/mikefarah/yq/releases/download/${VERSION}/${BINARY}" -O /usr/local/bin/yq
            sudo chmod +x /usr/local/bin/yq
        fi
    elif [[ "$OS" == "macos" ]]; then
        if command -v brew &> /dev/null; then
            brew install yq
        else
            echo "Homebrew not found. Please install Homebrew first: https://brew.sh"
            exit 1
        fi
    fi
    echo "✓ yq installed successfully"
else
    echo "✓ yq already installed"
fi

# Install jq (JSON processor)
if ! command -v jq &> /dev/null; then
    echo "Installing jq..."
    if [[ "$OS" == "linux" ]]; then
        if command -v apt-get &> /dev/null; then
            sudo apt-get install -y jq
        elif command -v yum &> /dev/null; then
            sudo yum install -y jq
        fi
    elif [[ "$OS" == "macos" ]]; then
        brew install jq
    fi
    echo "✓ jq installed successfully"
else
    echo "✓ jq already installed"
fi

# Install curl or wget (at least one is needed)
if ! command -v curl &> /dev/null && ! command -v wget &> /dev/null; then
    echo "Installing curl..."
    if [[ "$OS" == "linux" ]]; then
        if command -v apt-get &> /dev/null; then
            sudo apt-get install -y curl
        elif command -v yum &> /dev/null; then
            sudo yum install -y curl
        fi
    elif [[ "$OS" == "macos" ]]; then
        brew install curl
    fi
    echo "✓ curl installed successfully"
else
    if command -v curl &> /dev/null; then
        echo "✓ curl already installed"
    fi
    if command -v wget &> /dev/null; then
        echo "✓ wget already installed"
    fi
fi

echo ""
echo "All dependencies installed successfully!"
echo "You can now run: ./configure.sh"
