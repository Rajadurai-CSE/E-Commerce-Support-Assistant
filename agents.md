# AGENTS.md

Guidelines and instructions for AI coding agents working in this repository.

## Core Principles

1. **Keep Code Simple**
   - Prefer straightforward, readable solutions over clever or overly abstract code.
   - Avoid unnecessary dependencies, premature optimization, or deep nesting.
   - Write the minimum amount of code required to solve the problem cleanly.

2. **Always Generalize**
   - Design functions, modules, and utilities to be reusable and adaptable rather than tied to a single narrow use case.
   - Favor parameterization and clean interfaces over one-off logic.

3. **Do Not Hardcode Values**
   - Never hardcode configuration values, credentials, magic numbers, URLs, file paths, or environment-specific settings.
   - Use environment variables, configuration files, or constants passed in as parameters.
   - **If something requires clarification** (e.g., expected config names, default values, or edge-case behavior), pause and kindly ask the human before proceeding.

4. **Do Not Invent Solutions—Verify First**
   - Do not guess at missing requirements, undocumented APIs, or ambiguous business logic.
   - If you encounter a problem with multiple valid approaches or unclear specifications, present the options briefly and verify the preferred direction with the human before making changes.

5. **Comment Wherever Possible**
   - Write clear, concise comments explaining *why* a decision was made, not just *what* the code does.
   - Document function signatures, parameters, return values, and any non-obvious edge cases or assumptions.
   - Keep comments up to date whenever modifying existing code.

## Workflow Expectations

- **Before editing:** Review the existing project structure and conventions so new code fits seamlessly.
- **When blocked:** Clearly state what is ambiguous or missing, propose a concise question (with options if helpful), and wait for human confirmation.
- **After editing:** Keep changes scoped to the task and avoid modifying unrelated files.