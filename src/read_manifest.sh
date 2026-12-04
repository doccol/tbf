# Shared reader for lib/tbf/src/manifest.txt.
# Usage: . "$LIB/src/read_manifest.sh"
#        tbf_read_manifest "$LIB" "$HAL_BODY"
# Sets TBF_MANIFEST_SRCS to paths relative to lib/tbf/.
tbf_read_manifest() {
  local lib="$1"
  local body="$2"
  local line
  local manifest="$lib/src/manifest.txt"
  TBF_MANIFEST_SRCS=()
  if [[ ! -f "$manifest" ]]; then
    echo "error: missing $manifest" >&2
    return 2
  fi
  while IFS= read -r line || [[ -n "$line" ]]; do
    line="${line%$'\r'}"
    case "$line" in
      ''|\#*) continue ;;
      @HAL_BODY@) TBF_MANIFEST_SRCS+=("$body") ;;
      *) TBF_MANIFEST_SRCS+=("$line") ;;
    esac
  done < "$manifest"
  if [[ ${#TBF_MANIFEST_SRCS[@]} -eq 0 ]]; then
    echo "error: empty manifest $manifest" >&2
    return 2
  fi
}
