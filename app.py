import inspect
import json
import os
import re
import time
import streamlit as st
import streamlit.components.v1 as components
from dotenv import load_dotenv
from google import genai
from google.genai import types

from db import (
    create_client,
    create_meeting_record,
    create_tasks_bulk,
    list_clients,
    list_tasks,
    update_task_status,
)

load_dotenv()

st.set_page_config(
    page_title="AgencyFlow Lite",
    page_icon="⚡",
    layout="wide",
    initial_sidebar_state="expanded",
)

CUSTOM_CSS = """
<style>
    @import url('https://fonts.googleapis.com/css2?family=Space+Grotesk:wght@400;500;600;700&display=swap');

    html, body, .stApp {
        font-family: 'Space Grotesk', sans-serif;
        background:
            radial-gradient(circle at 14% 10%, rgba(124, 58, 237, 0.24), transparent 38%),
            radial-gradient(circle at 86% 14%, rgba(45, 212, 191, 0.14), transparent 36%),
            radial-gradient(circle at 55% 95%, rgba(236, 72, 153, 0.10), transparent 42%),
            #070510;
        color: #F5F3FF;
    }

    /* Hide default top header bar clutter while keeping sidebar toggle usable */
    [data-testid="stHeader"] {
        background: rgba(7, 5, 16, 0.55);
        backdrop-filter: blur(12px);
    }

    /* Left Sidebar Upgrade */
    [data-testid="stSidebar"] {
        background:
            linear-gradient(180deg, rgba(22, 14, 46, 0.96) 0%, rgba(10, 7, 22, 0.98) 100%);
        border-right: 1px solid rgba(167, 139, 250, 0.22);
        box-shadow: 12px 0 36px rgba(0, 0, 0, 0.55);
    }
    [data-testid="stSidebar"] > div:first-child {
        padding-top: 1.1rem;
    }

    .af-brand-box {
        background: linear-gradient(145deg, rgba(124, 58, 237, 0.24), rgba(15, 23, 42, 0.75));
        border: 1px solid rgba(196, 181, 253, 0.28);
        border-radius: 18px;
        padding: 16px;
        margin-bottom: 14px;
        box-shadow: 0 14px 30px rgba(0, 0, 0, 0.45), inset 0 1px 0 rgba(255, 255, 255, 0.12);
        transform: perspective(700px) rotateX(3deg);
    }
    .af-brand-title {
        font-size: 1.18rem;
        font-weight: 700;
        letter-spacing: -0.02em;
        color: #FFFFFF;
        display: flex;
        align-items: center;
        gap: 8px;
    }
    .af-brand-sub {
        font-size: 0.78rem;
        color: #C4B5FD;
        margin-top: 4px;
    }

    /* Sidebar radio turned into 3D-ish nav pills */
    [data-testid="stSidebar"] div[role="radiogroup"] {
        gap: 8px;
    }
    [data-testid="stSidebar"] div[role="radiogroup"] > label {
        background: rgba(255, 255, 255, 0.03);
        border: 1px solid rgba(167, 139, 250, 0.16);
        border-radius: 13px;
        padding: 10px 14px !important;
        margin: 0 !important;
        transition: transform 0.2s ease, border-color 0.2s ease, background 0.2s ease, box-shadow 0.2s ease;
        cursor: pointer;
    }
    [data-testid="stSidebar"] div[role="radiogroup"] > label:hover {
        transform: translateX(4px);
        border-color: rgba(45, 212, 191, 0.55);
        background: rgba(124, 58, 237, 0.16);
    }
    [data-testid="stSidebar"] div[role="radiogroup"] > label[data-checked="true"],
    [data-testid="stSidebar"] div[role="radiogroup"] > label:has(input:checked) {
        background: linear-gradient(135deg, rgba(124, 58, 237, 0.42), rgba(45, 212, 191, 0.16));
        border-color: rgba(94, 234, 212, 0.65);
        box-shadow: 0 10px 24px rgba(109, 40, 217, 0.35), inset 0 1px 0 rgba(255, 255, 255, 0.2);
        transform: translateX(5px);
    }

    /* 3D Hero Stage */
    .af-hero-3d {
        position: relative;
        overflow: hidden;
        background: linear-gradient(130deg, rgba(124, 58, 237, 0.22) 0%, rgba(17, 12, 36, 0.92) 55%, rgba(13, 148, 136, 0.16) 100%);
        border: 1px solid rgba(196, 181, 253, 0.26);
        border-radius: 22px;
        padding: 24px 26px;
        margin-bottom: 18px;
        box-shadow: 0 24px 60px rgba(0, 0, 0, 0.55), inset 0 1px 0 rgba(255, 255, 255, 0.14);
        transform: perspective(1000px) rotateX(1.5deg);
        transition: transform 0.35s ease, border-color 0.35s ease;
    }
    .af-hero-3d:hover {
        transform: perspective(1000px) rotateX(0deg) translateY(-2px);
        border-color: rgba(94, 234, 212, 0.45);
    }
    .af-hero-3d h1 {
        margin: 0;
        font-size: 1.75rem;
        font-weight: 700;
        letter-spacing: -0.03em;
        background: linear-gradient(90deg, #FFFFFF 0%, #DDD6FE 55%, #5EEAD4 100%);
        -webkit-background-clip: text;
        -webkit-text-fill-color: transparent;
    }
    .af-hero-3d p {
        margin: 6px 0 0;
        color: #C4B5FD;
        font-size: 0.95rem;
    }

    .af-pill {
        display: inline-flex;
        align-items: center;
        gap: 6px;
        padding: 4px 12px;
        border-radius: 999px;
        font-size: 0.74rem;
        font-weight: 700;
        letter-spacing: 0.06em;
        text-transform: uppercase;
        background: rgba(45, 212, 191, 0.14);
        color: #5EEAD4;
        border: 1px solid rgba(45, 212, 191, 0.38);
        margin-bottom: 10px;
    }

    /* 3D Tilt Cards */
    .af-card-3d {
        background: linear-gradient(160deg, rgba(28, 19, 56, 0.86), rgba(13, 9, 27, 0.92));
        border: 1px solid rgba(167, 139, 250, 0.22);
        border-radius: 18px;
        padding: 18px 20px;
        margin-bottom: 14px;
        box-shadow: 0 16px 34px rgba(0, 0, 0, 0.45), inset 0 1px 0 rgba(255, 255, 255, 0.08);
        transform: perspective(900px) rotateX(0deg) rotateY(0deg);
        transition: transform 0.28s ease, border-color 0.28s ease, box-shadow 0.28s ease;
    }
    .af-card-3d:hover {
        transform: perspective(900px) rotateX(2.5deg) rotateY(-2deg) translateY(-4px);
        border-color: rgba(139, 92, 246, 0.65);
        box-shadow: 0 24px 48px rgba(76, 29, 149, 0.38);
    }

    /* Inputs, Textareas, File Uploader */
    .stTextInput input, .stTextArea textarea, .stSelectbox div[data-baseweb="select"] > div {
        background: rgba(16, 11, 32, 0.88) !important;
        border: 1px solid rgba(167, 139, 250, 0.25) !important;
        border-radius: 12px !important;
        color: #F5F3FF !important;