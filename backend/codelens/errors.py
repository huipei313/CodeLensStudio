"""Errors whose message is written for the person using the application."""

from __future__ import annotations


class CodeLensError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status
