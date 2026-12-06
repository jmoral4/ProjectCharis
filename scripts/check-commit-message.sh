#!/bin/sh
set -eu

# Split the subject at the first colon-space. Attribution labels are free-form.
subject=$(sed -n '1p' "$1")
prefix=${subject%%: *}
message=${subject#*: }
has_text() {
    case "$1" in
        *[![:space:]]*) return 0 ;;
        *) return 1 ;;
    esac
}
if [ "$prefix" = "$subject" ] || ! has_text "$prefix" || ! has_text "$message"; then
    cat >&2 <<'EOF'
Invalid commit subject. Use <prefix>: <message>
Separate any nonempty label and message with a colon and a space.
Examples:
  USER: some message
  Astra-6.2: added local secret scanning support
  Fable-5.2: updated contributor instructions
  Gemini-4-Neon: verified the commit hooks
EOF
    exit 1
fi
