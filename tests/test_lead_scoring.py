"""Tests for the rule-based lead scoring and automatic tags."""

from packages.core.models.lead import ContactInfo, Lead, LeadPriority, LeadSource
from packages.ml.lead_scoring import priority_for_score, score_lead, scorer


def test_source_weights_include_linkedin_and_referral_ranks_first():
    assert scorer.source_weights[LeadSource.REFERRAL] == 30
    assert scorer.source_weights[LeadSource.LINKEDIN] == 22
    assert scorer.source_weights[LeadSource.LINKEDIN] > scorer.source_weights[LeadSource.DIRECT]


def test_score_is_capped_at_100_and_uses_all_factors():
    lead = Lead(
        name="Full Lead",
        source=LeadSource.REFERRAL,
        contact_info=ContactInfo(
            email="lead@example.com",
            phone="11999998888",
            company="Acme",
            title="Diretora",
        ),
        estimated_value=150000,
        product_interest="Enterprise Plan",
        utm_source="google",
        utm_medium="cpc",
        utm_campaign="q1",
    )
    assert score_lead(lead) == 100

    simple = Lead(
        name="Simple",
        source=LeadSource.DIRECT,
        contact_info=ContactInfo(company="Acme"),
    )
    assert score_lead(simple) == 25


def test_priority_thresholds():
    assert priority_for_score(80) == LeadPriority.URGENT
    assert priority_for_score(60) == LeadPriority.HIGH
    assert priority_for_score(40) == LeadPriority.MEDIUM
    assert priority_for_score(39) == LeadPriority.LOW


def test_tags_use_score_when_set_before_calling():
    lead = Lead(
        name="Hot",
        source=LeadSource.LINKEDIN,
        contact_info=ContactInfo(email="hot@example.com", company="Hot Co"),
        estimated_value=60000,
        score=80,
    )
    tags = scorer.suggest_tags(lead)
    assert "hot-lead" in tags
    assert "mid-market" in tags
    assert "paid-traffic" not in tags
