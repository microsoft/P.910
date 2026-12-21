#!/bin/bash
# ---------------------------------------------------------------------------------------------
#  Copyright (c) Microsoft Corporation. All rights reserved.
#  Licensed under the MIT License. See License.txt in the project root for license information.
# ---------------------------------------------------------------------------------------------

# Stop at the first failed command, so a failed conversion is not reported as success.
set -euo pipefail
trap 'echo "Error: configuration failed at line $LINENO; the generated files may be incomplete." >&2' ERR

# Default config file
CONFIG_FILE="configs/online.yaml"

# Parse command line arguments
while [[ $# -gt 0 ]]; do
    case $1 in
        -c|--config)
            if [[ $# -lt 2 || -z "$2" ]]; then
                echo "Error: $1 needs a config file, for example: $0 -c configs/online.yaml"
                exit 1
            fi
            CONFIG_FILE="$2"
            shift 2
            ;;
        *)
            echo "Unknown option: $1"
            exit 1
            ;;
    esac
done

# Check if yq is installed (YAML parser for bash)
if ! command -v yq &> /dev/null; then
    echo "Error: yq is required but not installed."
    echo "Install with: pip install yq"
    exit 1
fi

# Read YAML config
if [ ! -f "$CONFIG_FILE" ]; then
    echo "Error: Config file '$CONFIG_FILE' not found"
    exit 1
fi

echo "Using config file: $CONFIG_FILE"
echo ""

# Get base path
BASE_PATH=$(yq -r '.common.base_path' "$CONFIG_FILE")
if [ "$BASE_PATH" = "null" ] || [ -z "$BASE_PATH" ]; then
    BASE_PATH="."
fi
echo "Base path: $BASE_PATH"
echo ""

# Process convert section
echo "Processing file conversions..."
CONVERT_KEYS=$(yq -r '(.convert // {}) | keys[]' "$CONFIG_FILE")

if [ -z "$CONVERT_KEYS" ]; then
    echo "  No conversions found in config"
else
    while IFS= read -r key; do
        if [ -z "$key" ] || [ "$key" = "null" ]; then
            continue
        fi
        
        echo "----------------------------------------"
        echo "Processing: $key"
        
        # Get location (source file)
        LOCATION=$(yq -r ".convert[\"$key\"].location" "$CONFIG_FILE")
        echo "  Location: $LOCATION"
        
        # Get write_to (target file)
        WRITE_TO=$(yq -r ".convert[\"$key\"].write_to" "$CONFIG_FILE")
        echo "  Write_to: $WRITE_TO"
        
        # Get is_template flag
        IS_TEMPLATE=$(yq -r ".convert[\"$key\"].is_template" "$CONFIG_FILE")
        echo "  Is_template: $IS_TEMPLATE"
        
        # Construct source path
        SOURCE="$BASE_PATH/$LOCATION"
        
        # Determine target path
        if [ "$WRITE_TO" != "null" ] && [ -n "$WRITE_TO" ]; then
            TARGET="$BASE_PATH/$WRITE_TO"
        elif [ "$IS_TEMPLATE" = "true" ]; then
            # Remove .template extension
            TARGET="${SOURCE%.template}"
        else
            TARGET="$SOURCE"
        fi
        
        echo "  Full source: $SOURCE"
        echo "  Full target: $TARGET"
        
        # Check if source exists
        if [ ! -f "$SOURCE" ]; then
            echo "  ⚠ Warning: Source file '$SOURCE' not found, skipping..."
            continue
        fi
        
        # Create target directory
        TARGET_DIR=$(dirname "$TARGET")
        echo "  Creating directory: $TARGET_DIR"
        mkdir -p "$TARGET_DIR"
        
        # Copy source to target; an in-place conversion (target is the source file) only applies the substitutions
        if [ "$SOURCE" -ef "$TARGET" ]; then
            echo "  Converting $SOURCE in place"
        else
            echo "  Copying $SOURCE -> $TARGET"
            cp "$SOURCE" "$TARGET"
        fi
        
        # Check if substitutions exist
        HAS_SUBST=$(yq -r ".convert[\"$key\"].substitutions | if . then \"yes\" else \"no\" end" "$CONFIG_FILE")
        
        if [ "$HAS_SUBST" = "yes" ]; then
            echo "  Applying substitutions:"
            
            # Get substitution keys
            SUBST_KEYS=$(yq -r ".convert[\"$key\"].substitutions | keys[]" "$CONFIG_FILE")
            
            while IFS= read -r placeholder; do
                if [ -z "$placeholder" ] || [ "$placeholder" = "null" ]; then
                    continue
                fi
                
                # Get the value for this placeholder
                value=$(yq -r ".convert[\"$key\"].substitutions[\"$placeholder\"]" "$CONFIG_FILE")
                
                echo "    <<$placeholder>> -> $value"
                
                # sed with | as delimiter, so slashes need no escaping; escape \, & and | in the value, which
                # sed would otherwise treat as an escape, the matched text and the delimiter
                escaped_value=$(printf '%s' "$value" | sed -e 's/[\\&|]/\\&/g')
                sed -i "s|<<${placeholder}>>|${escaped_value}|g" "$TARGET"
            done <<< "$SUBST_KEYS"
            
            echo "  ✓ Substitutions complete"
        else
            echo "  No substitutions to apply"
        fi
        
        echo "  ✓ Conversion complete"
        
    done <<< "$CONVERT_KEYS"
fi

echo ""
echo "----------------------------------------"

# Process download section
echo ""
echo "Processing file downloads..."
DOWNLOAD_CHECK=$(yq -r '.download | if . == null then "null" else "exists" end' "$CONFIG_FILE")

if [ "$DOWNLOAD_CHECK" = "null" ]; then
    echo "  No downloads to process"
else
    DOWNLOAD_KEYS=$(yq -r '.download | keys[]' "$CONFIG_FILE")
    
    if [ -z "$DOWNLOAD_KEYS" ]; then
        echo "  No downloads to process"
    else
        while IFS= read -r key; do
            if [ -z "$key" ] || [ "$key" = "null" ]; then
                continue
            fi
            
            echo "Processing download: $key"
            
            # Same keys as configure.py: location is the URL, write_to one path or a list of paths
            URL=$(yq -r ".download[\"$key\"].location" "$CONFIG_FILE")
            TARGET_PATHS=$(yq -r ".download[\"$key\"].write_to | if type == \"array\" then .[] else . end" \
                "$CONFIG_FILE")
            if [ "$URL" = "null" ] || [ -z "$URL" ] || [ "$TARGET_PATHS" = "null" ] || [ -z "$TARGET_PATHS" ]; then
                echo "  Error: download '$key' needs location (the URL) and write_to (one path or a list)"
                exit 1
            fi
            echo "  URL: $URL"
            
            FIRST_TARGET=""
            while IFS= read -r target_path; do
                TARGET="$BASE_PATH/$target_path"
                echo "  Target: $TARGET"
                mkdir -p "$(dirname "$TARGET")"
                
                if [ -n "$FIRST_TARGET" ]; then
                    [ "$FIRST_TARGET" -ef "$TARGET" ] || cp "$FIRST_TARGET" "$TARGET"
                    continue
                fi
                
                # Download file
                if command -v curl &> /dev/null; then
                    DOWNLOAD=(curl -L -f -o "$TARGET" "$URL")
                elif command -v wget &> /dev/null; then
                    DOWNLOAD=(wget -O "$TARGET" "$URL")
                else
                    echo "  Error: Neither curl nor wget is installed"
                    exit 1
                fi
                
                if "${DOWNLOAD[@]}"; then
                    echo "  ✓ Download complete"
                else
                    echo "  ✗ Download failed"
                    exit 1
                fi
                FIRST_TARGET="$TARGET"
            done <<< "$TARGET_PATHS"
            
        done <<< "$DOWNLOAD_KEYS"
    fi
fi

echo ""
echo "✓ All tasks completed successfully!"
