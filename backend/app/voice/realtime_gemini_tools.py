"""Gemini Live API function tool declarations for grounded KB search and human handoff."""

from google.genai import types as genai_types

from app.voice.realtime_tools import TOOL_HANDOFF_HUMAN, TOOL_SEARCH_KB


def build_gemini_live_tools() -> list[genai_types.Tool]:
    """Build Gemini Live function declarations for grounded KB search and human handoff."""
    return [
        genai_types.Tool(
            function_declarations=[
                genai_types.FunctionDeclaration(
                    name=TOOL_SEARCH_KB,
                    description=(
                        "Search the shop's private knowledge base (products, prices, shipping, "
                        "promotions, return policy) before answering customer questions."
                    ),
                    parameters=genai_types.Schema(
                        type=genai_types.Type.OBJECT,
                        properties={
                            "query": genai_types.Schema(
                                type=genai_types.Type.STRING,
                                description="Concise Thai search query from customer question.",
                            )
                        },
                        required=["query"],
                    ),
                ),
                genai_types.FunctionDeclaration(
                    name=TOOL_HANDOFF_HUMAN,
                    description=(
                        "Transfer the customer to a human shop admin when the answer is not in "
                        "the knowledge base, customer asks for an admin, or seems frustrated."
                    ),
                    parameters=genai_types.Schema(
                        type=genai_types.Type.OBJECT,
                        properties={
                            "reason": genai_types.Schema(
                                type=genai_types.Type.STRING,
                                description="Short reason for handing off to a human admin.",
                            ),
                            "customer_question": genai_types.Schema(
                                type=genai_types.Type.STRING,
                                description="Summary of the customer's question or request.",
                            ),
                        },
                        required=["reason", "customer_question"],
                    ),
                ),
            ]
        )
    ]
