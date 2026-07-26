from pydantic import BaseModel
from typing import Literal, Optional, List, Dict, Union

DomainType = Literal[
    "AI / Agents",
    "Azure Cloud",
    "Python",
    "Workflow Tools",
    "SQL & Data",
    "Architecture",
    "C#",
    "System Design"
]

ModeType = Literal["Professional", "Creative"]
PlatformType = Literal["LinkedIn", "Medium", "Company Blog", "Dev Community"]

StyleType = Literal["Deep Dive Guide", "Case Study", "Quick Tutorial", "Thought Leadership"]
AudienceType = Literal["Beginners", "Developers & Architects", "C-Suite / Executives"]

class ImageData(BaseModel):
    description: str
    url: Optional[str]
    alt: str

class EthicsReport(BaseModel):
    passed: bool
    summary: str
    details: Optional[Dict[str, str]] = None

class EvaluationReport(BaseModel):
    technical_accuracy: int
    clarity_structure: int
    creative_effectiveness: int
    professional_tone: int
    ethical_compliance: int
    revision_needed: bool
    revision_instructions: Optional[str] = None

class SourceDocument(BaseModel):
    source: str
    domain: str
    reference_link: Optional[str] = None

class ArticleRequest(BaseModel):
    description: str
    domain: DomainType
    mode: ModeType
    platform: PlatformType
    include_code_examples: bool = True
    audience: AudienceType = "Developers & Architects"
    style: StyleType = "Deep Dive Guide"

class ArticleResponse(BaseModel):
    article: str
    images: List[ImageData]
    linkedin_summary: str
    hashtags: Union[str, List[str]]
    ethics_report: EthicsReport
    evaluation_report: EvaluationReport
    sources: Optional[List[SourceDocument]] = None

class LinkedInPostRequest(BaseModel):
    summary: str
    hashtags: Union[str, List[str]]
    title: Optional[str] = None
    article: Optional[str] = None

class IngestRequest(BaseModel):
    source: str
    domain: DomainType
    content: str
    reference_link: Optional[str] = None
