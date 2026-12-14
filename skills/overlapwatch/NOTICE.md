# Source and changes

Adapted from overlapwatch (Ahmed Mansy, MIT), public commit dd4977c9a6ae4d10b985c6cb1269ffb5aee0c540. The publisher retains the copyright and license notice.

The standalone script combines the Git, symbol-detection and comparison modules with a read-only reporting entry point. It does not contain hook, notifier, watcher, MCP server or merge commands. It disables external diff drivers and text converters, avoids following worktree content symlinks, and caps detailed output.
