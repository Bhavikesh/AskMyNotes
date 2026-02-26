import logging
from typing import List
from pathlib import Path
import aiohttp
from groq import AsyncGroq
import re

from app.config import get_settings
from app.services.document_loader import DocumentLoader

logger = logging.getLogger(__name__)
settings = get_settings()


class QueryProcessor:
    """Process document queries using Groq AI"""
    
    def __init__(self):
        self.groq_client = AsyncGroq(api_key=settings.GROQ_API_KEY)
        self.model = settings.GROQ_MODEL
        self.temperature = settings.LLM_TEMPERATURE
        self.max_tokens = settings.LLM_MAX_TOKENS
    
    async def process_document_and_queries(
        self, 
        document_source: str, 
        questions: List[str]
    ) -> List[str]:
        """Process a document and answer multiple questions."""
        # Extract document text
        document_text = await self._extract_text(document_source)
        
        if not document_text:
            raise ValueError("Could not extract text from document")
        
        logger.info(f"Extracted {len(document_text)} characters from document")
        
        # Process each question
        answers = []
        for question in questions:
            answer = await self._process_single_query(document_text, question)
            answers.append(answer)
        
        return answers
    
    async def _extract_text(self, document_source: str) -> str:
        """Extract text from document (PDF, DOCX, or URL)"""
        # Use DocumentLoader for all extraction
        return await DocumentLoader.load_and_extract(document_source)
    
    async def _extract_from_url(self, url: str) -> str:
        """Download and extract text from URL"""
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(url) as response:
                    if response.status != 200:
                        raise ValueError(f"Failed to download document: HTTP {response.status}")
                    
                    content = await response. read()
                    
                    # Save temporarily and extract
                    import tempfile
                    with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as tmp:
                        tmp.write(content)
                        tmp_path = tmp.name
                    
                    try:
                        text = self._extract_from_pdf(Path(tmp_path))
                        return text
                    finally:
                        Path(tmp_path).unlink(missing_ok=True)
        
        except Exception as e:
            logger.error(f"URL extraction failed: {e}")
            raise ValueError(f"Failed to extract text from URL: {e}")
    
    async def _process_single_query(self, document_text: str, question: str) -> str:
        """Process a single question using Groq AI"""
        
        # Truncate document if too long
        max_doc_length = 15000
        if len(document_text) > max_doc_length:
            document_text = document_text[:max_doc_length] + ".. .\n[Document truncated]"
        
        # Create prompt
        prompt = self._create_prompt(document_text, question)
        
        try:
            # Call Groq API
            response = await self.groq_client. chat.completions.create(
                model=self.model,
                messages=[
                    {
                        "role": "system",
                        "content": """You are an expert insurance claims adjudicator with 20+ years of experience. You analyze policy documents and make precise claim decisions following standard insurance industry practices. 

CRITICAL RULES:
1.  APPROVED means the claim is FULLY payable (subject to Sum Insured limit)
2. REJECTED means the claim is NOT payable at all
3. PARTIAL COVERAGE only applies when:
   - Room category upgrade causes proportionate deduction
   - Specific sub-limits apply to certain heads
   - Co-payment percentage applies
   - Deductibles apply
   - Some items are non-payable/excluded
   
4. If room category MATCHES eligible category → NO proportionate deduction → APPROVED (not partial)
5.  ALWAYS calculate and state the exact reimbursement amount
6. If Sum Insured is not given, assume it is sufficient unless claim amount exceeds typical policy limits
7.  Accidents are covered from Day 1 (no waiting period)
8. Be precise with amounts — show calculations clearly"""
                    },
                    {
                        "role": "user",
                        "content": prompt
                    }
                ],
                temperature=self.temperature,
                max_tokens=self.max_tokens
            )
            
            answer = response.choices[0].message.content.strip()
            logger.info(f"Generated answer ({len(answer)} chars)")
            
            return answer
        
        except Exception as e:
            logger.error(f"Groq API call failed: {e}")
            raise ValueError(f"AI processing failed: {e}")
    
    def _create_prompt(self, document_text: str, question: str) -> str:
        """Create structured prompt for Groq with proper claims logic"""
        
        return f"""You are analyzing an insurance policy document to answer a claim-related question. 

        POLICY DOCUMENT:
        {document_text}

        CLAIM QUESTION:
        {question}

        INSTRUCTIONS:
        Provide a concise, structured answer in this EXACT format:

        Decision: [APPROVED / REJECTED / PARTIAL COVERAGE]

        Reimbursement Amount: ₹[EXACT AMOUNT]

        Relevant Clauses: [Quote 1-2 key policy clauses/sections that directly apply]

        Explanation: [Provide a brief 3-4 sentence explanation covering:]
        - Coverage eligibility and any exclusions
        - Room category match (if applicable) and whether proportionate deduction applies
        - Final payable amount calculation
        - Key reason for the decision

        DECISION RULES:
        - APPROVED: Claim fully payable (room matches, no exclusions, within limits)
        - REJECTED: Not covered (exclusion, waiting period, non-covered treatment)
        - PARTIAL COVERAGE: Only when actual deduction applies (room upgrade proportionate deduction, sub-limits, co-pay, some items excluded)

        CRITICAL:
        - If room category MATCHES eligible category → APPROVED (not partial)
        - ALWAYS state exact reimbursement amount in ₹
        - If Sum Insured not given, assume sufficient unless claim > ₹10 lakhs
        - Accidents covered Day 1
        - Be concise but precise - max 100 words for explanation"""