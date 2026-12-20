"""Versioned policy sources and PostgreSQL full-text evidence retrieval."""

from ecommerce_api.knowledge.service import search_documents, seed_knowledge

__all__ = ["search_documents", "seed_knowledge"]
