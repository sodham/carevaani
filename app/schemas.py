"""Structured outputs the Gemini agents must return (enforced with response schemas)."""
from __future__ import annotations

from typing import List, Optional
from pydantic import BaseModel, Field


class Vitals(BaseModel):
    bp_systolic: Optional[int] = Field(None, description="Systolic blood pressure in mmHg, if spoken")
    bp_diastolic: Optional[int] = Field(None, description="Diastolic blood pressure in mmHg, if spoken")
    sugar_mg_dl: Optional[int] = Field(None, description="Blood sugar / glucose in mg/dL, if spoken")
    sugar_type: Optional[str] = Field(None, description="fasting | random | post-meal, if known")
    temperature_f: Optional[float] = Field(None, description="Body temperature in Fahrenheit (convert from Celsius if needed)")
    pulse: Optional[int] = Field(None, description="Pulse / heart rate per minute")
    spo2: Optional[int] = Field(None, description="Oxygen saturation in percent")


class MedicationEvent(BaseModel):
    name: str = Field(description="Medicine name as matched to the care plan where possible")
    status: str = Field(description="given | missed | refused | delayed | unknown")
    note: Optional[str] = None


class VisitRecord(BaseModel):
    language_detected: str = Field(description="ISO code of the language the attendant spoke: te, hi, ta, kn, en, or mixed")
    transcript_original: str = Field(description="Verbatim transcript in the original language and script")
    transcript_english: str = Field(description="Faithful English translation of the transcript")
    vitals: Vitals
    medications: List[MedicationEvent] = Field(default_factory=list)
    meals_and_fluids: Optional[str] = Field(None, description="What was eaten/drunk, appetite, swallowing")
    mobility_activity: Optional[str] = Field(None, description="Walking, exercise, physiotherapy, transfers")
    mood_cognition: Optional[str] = Field(None, description="Mood, confusion, sleep, behaviour")
    symptoms: List[str] = Field(default_factory=list, description="Each symptom or complaint mentioned, in English")
    incidents: List[str] = Field(default_factory=list, description="Falls, injuries, bleeding, choking, wandering etc., in English")
    pain_score: Optional[int] = Field(None, description="0-10 if mentioned")
    attendant_questions: List[str] = Field(default_factory=list, description="Questions the attendant asked, in English")
    not_mentioned: List[str] = Field(default_factory=list, description="Care-plan items the attendant did NOT report (e.g. 'morning BP', 'evening Metformin')")


class Flag(BaseModel):
    severity: str = Field(description="red | amber | green")
    title: str = Field(description="Short title, e.g. 'Possible fall with head impact'")
    evidence: str = Field(description="What in the report supports this, quoting the transcript where possible")
    care_plan_link: Optional[str] = Field(None, description="Which care-plan rule/goal this relates to")
    suggested_action: str = Field(description="Suggested next step for the NURSE to confirm. Never a diagnosis or a dose change.")


class CareAssessment(BaseModel):
    vitals_from_transcript: Vitals = Field(description="EVERY vital-sign reading present in the visit record OR its transcripts (numbers as digits; Fahrenheit). Fill even if the record's vitals field missed it.")
    medications_from_transcript: List[MedicationEvent] = Field(default_factory=list, description="Every medicine event mentioned in the transcripts, matched to the care plan")
    overall_status: str = Field(description="red | amber | green for the visit as a whole")
    flags: List[Flag] = Field(default_factory=list)
    follow_up_question: Optional[str] = Field(
        None, description="ONE short question back to the attendant in THEIR language and script, about the most important missing/unclear item. Null if nothing is missing.")
    follow_up_question_english: Optional[str] = None
    attendant_reply: str = Field(description="A short, warm confirmation to the attendant in THEIR language and script (1-2 sentences), e.g. that the report is saved and what to do next.")
    nurse_summary: str = Field(description="3-5 line clinical-style English summary for the nurse")
    family_update: str = Field(description="Warm, plain update for the family in the FAMILY's language and script, 3-5 sentences. No diagnoses, no medicine changes, no alarming speculation; if a red flag is pending nurse review, say the nurse is reviewing and will call.")
    family_update_english: str = Field(description="English version of family_update")
