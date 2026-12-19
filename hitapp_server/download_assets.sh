#!/bin/bash
# ---------------------------------------------------------------------------------------------
#  Copyright (c) Microsoft Corporation. All rights reserved.
#  Licensed under the MIT License. See License.txt in the project root for license information.
# ---------------------------------------------------------------------------------------------
# Download jQuery and Bootstrap once, so the pages load them from this server instead of a CDN.
# Run from the hitapp_server folder.

set -euo pipefail

cd "$(dirname "$0")"

echo "Downloading jQuery and Bootstrap assets..."

# Create the target directories if they don't exist
mkdir -p ./static/assets
mkdir -p ./front-end/static/js
mkdir -p ./front-end/static/css

# Download jQuery
echo "Downloading jQuery..."
curl -fsSL -o ./static/assets/jquery.min.js https://ajax.googleapis.com/ajax/libs/jquery/3.2.1/jquery.min.js

# Download Bootstrap JS
echo "Downloading Bootstrap JS..."
curl -fsSL -o ./static/assets/bootstrap.min.js https://maxcdn.bootstrapcdn.com/bootstrap/3.3.7/js/bootstrap.min.js

# Download Bootstrap CSS
echo "Downloading Bootstrap CSS..."
curl -fsSL -o ./static/assets/bootstrap.min.css https://maxcdn.bootstrapcdn.com/bootstrap/3.3.7/css/bootstrap.min.css

# Copy to front-end static directory
echo "Copying files to front-end/static..."
cp ./static/assets/jquery.min.js ./front-end/static/js/
cp ./static/assets/bootstrap.min.js ./front-end/static/js/
cp ./static/assets/bootstrap.min.css ./front-end/static/css/

echo "✓ jQuery and Bootstrap have been downloaded and copied to:"
echo "  - ./static/assets (for API)"
echo "  - ./front-end/static (for frontend)"