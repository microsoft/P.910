#!/bin/bash
# ---------------------------------------------------------------------------------------------
#  Copyright (c) Microsoft Corporation. All rights reserved.
#  Licensed under the MIT License. See License.txt in the project root for license information.
# ---------------------------------------------------------------------------------------------

set -e

echo "Setting up HIT App Server configuration on Ubuntu..."

# Make scripts executable
chmod +x install_dependencies.sh
chmod +x configure.sh

# Install dependencies
echo "Installing dependencies..."
./install_dependencies.sh

# Run configuration
echo "Running configuration..."
./configure.sh -c configs/online.yaml

echo "Setup complete!"
