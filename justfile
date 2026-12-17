# MCP+ - Development Workflow Commands
# https://just.systems/
#
# Commands are organized into modules. Run `just` to see top-level commands,
# or `just list-<module>` to see commands in a specific module:
#   just list-coderabbit    - AI code review commands
#   just list-dev           - Development utilities
#   just list-documentation - Documentation commands
#   just list-freecad       - FreeCAD plugin/macro commands
#   just list-install       - Installation commands
#   just list-mcp           - MCP server commands
#   just list-quality       - Code quality commands
#   just list-testing       - Test commands
#
# Or use `just list-all` to see all commands from all modules at once.

# Import modules
mod coderabbit 'just/coderabbit.just'
mod dev 'just/dev.just'
mod documentation 'just/documentation.just'
mod freecad 'just/freecad.just'
mod install 'just/install.just'
mod mcp 'just/mcp.just'
mod quality 'just/quality.just'
mod testing 'just/testing.just'

# Local-only modules (not in the repo): loaded when the file is there
mod? docker 'just/docker.just'
mod? release 'just/release.just'

# Default recipe - show top-level commands and available modules
default:
    @just --list --unsorted

# =============================================================================
# Setup & Installation
# =============================================================================

# Full development environment setup (installs deps + pre-commit hooks)
setup: (dev::install-deps) (dev::install-pre-commit)
    @echo "Development environment ready!"

# =============================================================================
# Combined Workflows
# =============================================================================

# Run all quality checks and unit/coverage tests (use before committing)
all: (quality::check) (testing::cov)
    @echo "All checks (minus integration) passed!"

# Run all quality checks and ALL tests including integration
all-with-integration: (quality::check) (testing::cov) (testing::integration-freecad-auto)
    @echo "All checks and integration tests passed!"

# =============================================================================
# Module Listings (use these to explore available commands)
# =============================================================================

# List ALL commands from all modules
list-all:
    @just --list --list-submodules

# List AI code review commands
list-coderabbit:
    @just --list coderabbit

# List development utility commands
list-dev:
    @just --list dev

# List documentation commands
list-documentation:
    @just --list documentation

# List FreeCAD plugin and macro commands
list-freecad:
    @just --list freecad

# List installation commands
list-install:
    @just --list install

# List MCP server commands
list-mcp:
    @just --list mcp

# List code quality commands
list-quality:
    @just --list quality

# List testing commands
list-testing:
    @just --list testing
