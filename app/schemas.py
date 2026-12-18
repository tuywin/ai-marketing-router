from pydantic import BaseModel, Field


class DomainCreateRequest(BaseModel):
    host: str = Field(..., min_length=3, description="Customer custom domain (e.g., go.customer.com)")
    tenant_name: str = Field(default="", description="Customer or brand name")
    default_slug: str = Field(default="", description="Default campaign slug served at root (/)")
    verify_now: bool = Field(default=False, description="Run live DNS CNAME verification immediately on creation")


class DomainUpdateRequest(BaseModel):
    tenant_name: str | None = None
    default_slug: str | None = None
    active: bool | None = None
    verified: bool | None = None


class DomainVerifyResponse(BaseModel):
    host: str
    expected_cname_target: str
    verified: bool
    matched_via: str = ""
    cname_records: list[str] = Field(default_factory=list)
    a_records: list[str] = Field(default_factory=list)
    target_a_records: list[str] = Field(default_factory=list)
    message: str = ""


class PublishPageRequest(BaseModel):
    host: str = Field(..., min_length=3, description="Target customer domain (e.g., go.customer.com)")
    slug: str = Field(..., min_length=1, description="Campaign URL slug (e.g., startup-tr)")
    html: str = Field(..., min_length=20, description="Full HTML document to publish")
    campaign_tag: str = Field(default="", description="Campaign attribution tag")
    source_version: int = Field(default=1, description="Source version from the landing page agent")
    set_as_default: bool = Field(default=False, description="Set this slug as the domain root page (/)")


class PublishFromAgentRequest(BaseModel):
    host: str = Field(..., min_length=3, description="Target customer domain (e.g., go.customer.com)")
    slug: str = Field(default="", description="Target URL slug (defaults to agent_slug if omitted)")
    agent_slug: str = Field(..., min_length=1, description="Page slug on Component 1 (ai-landing-page-agent)")
    agent_version: int | None = Field(default=None, description="Specific version (defaults to active version)")
    agent_url: str = Field(default="", description="Component 1 API base URL (defaults to AGENT_API_URL)")
    agent_api_key: str = Field(default="", description="Optional Component 1 Bearer token")
    portable: bool = Field(default=True, description="Fetch HTML with locally uploaded images embedded as base64")
    set_as_default: bool = Field(default=False, description="Set this slug as the domain root page (/)")


class CachePurgeRequest(BaseModel):
    host: str = Field(..., min_length=3, description="Domain to purge")
    slug: str = Field(default="", description="Optional slug to purge (leave empty to purge the entire domain)")


class TrackingEventRequest(BaseModel):
    slug: str = Field(..., min_length=1, description="Landing page slug")
    event_type: str = Field(..., min_length=1, description="pageview | cta_click | whatsapp_click | form_submit")
    campaign_tag: str = ""
    utm_source: str = ""
    utm_medium: str = ""
    utm_campaign: str = ""
    ref: str = ""
    cta_label: str = ""
    target_url: str = ""
    lead_name: str = ""
    lead_email: str = ""
    lead_phone: str = ""
    lead_company: str = ""
    lead_note: str = ""
