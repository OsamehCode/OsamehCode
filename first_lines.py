#!/usr/bin/env python3
"""Find every README.md file recursively and print its path + first non-empty line."""

import os


def first_non_empty_line(path: str, encoding: str = "utf-8") -> str:
    """Return the first non-empty line of a file, or a placeholder."""
    try:
        with open(path, "r", encoding=encoding) as fh:
            for line in fh:
                stripped = line.strip()
                if stripped:
                    return stripped
    except UnicodeDecodeError:
        # Retry with a fallback encoding for files that aren't UTF-8
        with open(path, "r", encoding="latin-1") as fh:
            for line in fh:
                stripped = line.strip()
                if stripped:
                    return stripped
    return "<empty file>"


def main() -> None:
    root = os.getcwd()
    readme_paths = []

    for dirpath, dirnames, filenames in os.walk(root):
        # Skip the .git directory so we don't read version-control internals
        if ".git" in dirnames:
            dirnames.remove(".git")
        if "README.md" in filenames:
            readme_paths.append(os.path.join(dirpath, "README.md"))

    for readme_path in sorted(readme_paths):
        print(f"{readme_path}: {first_non_empty_line(readme_path)}")


if __name__ == "__main__":
    main()
