# services/investigator

Agent investigations (LangGraph inside Temporal activities, C-4). **Agent code:** the import-linter contract `agents-no-db-drivers` forbids any DB/object-store driver here (I-2); all external access goes MCP tool → Cedar → credential broker → adapter. **Status:** empty package.
