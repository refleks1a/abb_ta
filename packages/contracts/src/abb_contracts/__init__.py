"""Typed JSON contracts shared across the scraper, application API, and RAG service.

Every payload that crosses a process boundary is defined here once, so a change to a
contract is a single reviewed edit that both sides type-check against.
"""
