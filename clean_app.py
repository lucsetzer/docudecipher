# clean_app.py
from fastapi import FastAPI, Request, Cookie, Form, Query, File, UploadFile
from fastapi.responses import RedirectResponse, HTMLResponse
from fastapi.templating import Jinja2Templates
from shared.auth import verify_magic_link
from dotenv import load_dotenv
from requests.exceptions import Timeout, ConnectionError
import requests
import os
import html
import re
from layout import layout
import uuid
import time
import asyncio

app = FastAPI()

analysis_queue = {} 

template_dir = os.path.join(os.path.dirname(__file__), "dashboard", "templates")
templates = Jinja2Templates(directory=template_dir)

print(f"Template directory: {template_dir}")
print(f"Directory exists: {os.path.exists(template_dir)}")

load_dotenv()

# ==================== PROMPT WIZARD ROUTES BEGIN ====================

def call_deepseek_for_prompt(goal, audience, depth, style, tone, user_prompt):
    """Call DeepSeek API to generate a direct answer based on wizard parameters."""
    api_key = os.getenv("DEEPSEEK_API_KEY")
    if not api_key:
        return "## Error: DeepSeek API key not configured"
    
    system_prompt = f"""You are an expert AI assistant. Generate a polished, ready‑to‑use answer based on the user's request and the following specifications:

- Goal: {goal}
- Target audience: {audience}
- Desired depth: {depth}
- Preferred style: {style}
- Desired tone: {tone}

CRITICAL FORMATTING RULES:
1. **Start with a one‑sentence summary** of the answer.
2. Use **short paragraphs** (max 3 sentences each).
3. For code or examples, provide a **brief explanation first**, then put the code in a distinct block.
4. Use **bullet points** or **numbered steps** for any list or sequence.
5. End with **2‑3 key takeaways** (concise, actionable).
6. Avoid walls of text; keep sections visually distinct with clear line breaks.
7. Match the tone ({tone}) and tailor complexity for {audience}.

- If the request involves a lecture, workshop, or tutorial:
  * Provide a clear timeline (e.g., "0‑5 min: Introduction", "5‑15 min: Basics").
  * Separate each major concept into its own section with a heading.
  * Include 2‑3 code examples with line‑by‑line explanations.
  * Add 1‑2 interactive exercises or questions for the audience.
  * Conclude with a summary and suggested next steps.
- For "expert" depth, include advanced tips, common pitfalls, and best practices.

IMPORTANT:
- Provide a complete, self‑contained answer — do NOT output a meta‑prompt or instructions.
- Structure the answer appropriately for the specified style ({style}).
- Only provide code examples if the user’s request specifically asks for code, programming, or technical implementation.
- For non‑technical topics (e.g., animal training, writing, planning), use plain English instructions, bullet points, or step‑by‑step guides without pseudocode.
- If depth is "comprehensive" or "expert", include examples, steps, or citations as needed.
- Do not add any introductory or concluding meta‑commentary."""

    user_message = f"""Original request: "{user_prompt}"

Generate a detailed, comprehensive answer suitable for a {depth}-level audience. 
- If this is a lecture or tutorial, provide a full session outline with timing, examples, and exercises.
- Be thorough and instructional; do not skip steps.
- Aim for approximately 1000‑1500 words if depth is 'expert' or 'comprehensive'.

Final answer:"""

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json"
    }
    
    data = {
        "model": "deepseek-chat",
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_message}
        ],
        "temperature": 0.7,
        "max_tokens": 2500
    }
    
    try:
        response = requests.post(
            "https://api.deepseek.com/chat/completions",
            headers=headers,
            json=data,
            timeout=45
        )
        if response.status_code == 200:
            result = response.json()
            return result["choices"][0]["message"]["content"].strip()
        else:
            return f"## API Error {response.status_code}\n{response.text}"
    except Exception as e:
        return f"## Error: {str(e)}"

# ========== ICON MAPPING ==========
ICON_MAP = {
    # Goals
    "explain": "fa-solid fa-comment-dots",
    "create": "fa-solid fa-lightbulb",
    "analyze": "fa-solid fa-chart-bar",
    "solve": "fa-solid fa-puzzle-piece",
    "brainstorm": "fa-solid fa-brain",
    "edit": "fa-solid fa-pen-to-square",
    
    # Audiences
    "general": "fa-solid fa-users",
    "experts": "fa-solid fa-user-tie",
    "students": "fa-solid fa-graduation-cap",
    "business": "fa-solid fa-briefcase",
    "technical": "fa-solid fa-code",
    "beginners": "fa-solid fa-person-circle-question",
    
        # Depth levels (Step 3)
    "quick": "fa-solid fa-bolt",
    "balanced": "fa-solid fa-scale-balanced",
    "comprehensive": "fa-solid fa-book",
    "expert": "fa-solid fa-microscope",
    
    # Styles
    "direct": "fa-solid fa-bullseye",
    "structured": "fa-solid fa-layer-group",
    "creative": "fa-solid fa-palette",
    "technical": "fa-solid fa-microchip",
    "conversational": "fa-solid fa-comments",
    "step-by-step": "fa-solid fa-shoe-prints",
    
    # Tones
    "professional": "fa-solid fa-suitcase",
    "friendly": "fa-solid fa-face-smile",
    "authoritative": "fa-solid fa-graduation-cap",
    "enthusiastic": "fa-solid fa-fire",
    "neutral": "fa-solid fa-balance-scale",
    "humorous": "fa-solid fa-face-laugh-beam",
}

def format_ai_output(raw_text):
    """Convert basic Markdown and code fences to HTML."""
    if not raw_text:
        return ""
    
    # 1. Escape HTML entities
    text = html.escape(raw_text)
    
    # 2. Convert code fences
    def replace_code(match):
        lang = match.group(1) or ""
        code = match.group(2)
        return f'<pre><code class="language-{lang}">{code}</code></pre>'
    
    text = re.sub(r'```(\w*)\n(.*?)```', replace_code, text, flags=re.DOTALL)
    
    # 3. Convert headings (## → h3, ### → h4)
    text = re.sub(r'^### (.*?)$', r'<h4>\1</h4>', text, flags=re.MULTILINE)
    text = re.sub(r'^## (.*?)$', r'<h3>\1</h3>', text, flags=re.MULTILINE)
    
    # 4. Convert line breaks (two newlines → <br><br>)
    text = text.replace('\n\n', '<br><br>')
    
    return text

@app.get("/prompt-wizard/intro")
async def prompt_wizard_intro(request: Request, session: str = Cookie(default=None)):
    """Prompt Wizard introduction page"""
    if not session:
        return RedirectResponse("/login?next=/prompt-wizard/intro")
    
    email = verify_magic_link(session, mark_used=False)
    if not email:
        return RedirectResponse("/login")
    
    return templates.TemplateResponse("prompt_wizard_intro.html", {
        "request": request,
        "user_email": email
    })

print("=" * 60)
print("✅ ROUTES REGISTERED:")
for route in app.routes:
    if hasattr(route, "path"):
        print(f"  {route.path}")
print("=" * 60)

@app.get("/prompt-wizard/generate", response_class=HTMLResponse)
async def generate_optimized_prompt(
    request: Request,
    goal: str,
    audience: str,
    depth: str,      
    style: str,
    tone: str,
    prompt: str,
    session: str = Cookie(default=None)
):
    """Generate the final optimized prompt"""
    # Auth
    if not session:
        return RedirectResponse(f"/login?next=/prompt-wizard/generate?goal={goal}&audience={audience}&platform={platform}&style={style}&tone={tone}&prompt={prompt}")
    email = verify_magic_link(session, mark_used=False)
    if not email:
        return RedirectResponse("/login")

    # TODO: Add token check/deduction here (optional for now)

    # Call DeepSeek
    optimized = call_deepseek_for_prompt(goal, audience, depth, style, tone, prompt)

    # ========== ADD THESE LINES HERE (Python code) ==========
    goal_display = goal.capitalize() if goal else "General"
    audience_display = audience.capitalize() if audience else "General Public"
    depth_display = depth.replace("-", " ").title() if depth else "Balanced"
    style_display = style.replace("-", " ").title() if style else "Direct"
    tone_display = tone.capitalize() if tone else "Professional"
    # =======================================================

    # Result page - NOW you can use the variables
    content = f'''
    <article>
        <header style="text-align: center; margin-bottom: 2rem;">
            <hgroup>
                <h1><i class="fas fa-check-circle" style="color: #0cc0df;"></i> AI Response Ready!</h1>
                
                <p style="color: #9ca3af; margin: 0.5rem 0;">
                    Your AI response for <strong style="color: white;">{goal_display}</strong> 
                    targeting <strong style="color: white;">{audience_display}</strong> 
                    with <strong style="color: white;">{depth_display}</strong> depth, 
                    in a <strong style="color: white;">{style_display}</strong> style 
                    and <strong style="color: white;">{tone_display}</strong> tone.
                </p>
            </hgroup>
            
            <div style="
                background: rgba(12, 192, 223, 0.1);
                border: 1px solid rgba(12, 192, 223, 0.3);
                border-radius: 8px;
                padding: 1rem;
                margin: 1rem auto;
                max-width: 800px;
                text-align: left;
            ">
                <div style="display: grid; grid-template-columns: repeat(5, 1fr); gap: 0.5rem; text-align: center;">
                    <div>
                        <small style="color: #9ca3af;">Goal</small><br>
                        <strong style="color: white;">{goal_display}</strong>
                    </div>
                    <div>
                        <small style="color: #9ca3af;">Audience</small><br>
                        <strong style="color: white;">{audience_display}</strong>
                    </div>
                    <div>
                        <small style="color: #9ca3af;">Depth</small><br>
                        <strong style="color: white;">{depth_display}</strong>
                    </div>
                    <div>
                        <small style="color: #9ca3af;">Style</small><br>
                        <strong style="color: white;">{style_display}</strong>
                    </div>
                    <div>
                        <small style="color: #9ca3af;">Tone</small><br>
                        <strong style="color: white;">{tone_display}</strong>
                    </div>
                </div>
            </div>
        </header>
        
        <!-- Rest of your HTML stays the same... -->
    '''

    return layout("Generated Prompt", content)

@app.get("/prompt-wizard/step/1", response_class=HTMLResponse)
async def prompt_wizard_step1(request: Request, session: str = Cookie(default=None)):
    """Step 1: Goal selection"""
    # Auth check
    if not session:
        return RedirectResponse("/login?next=/prompt-wizard/step/1")
    email = verify_magic_link(session, mark_used=False)
    if not email:
        return RedirectResponse("/login")

    goals = [
        ("explain", "Explain", "Break down complex topics", "fa-solid fa-comment-dots"),
        ("create", "Create", "Generate content or ideas", "fa-solid fa-lightbulb"),
        ("analyze", "Analyze", "Review data or text", "fa-solid fa-chart-bar"),
        ("solve", "Solve", "Find solutions to problems", "fa-solid fa-puzzle-piece"),
        ("brainstorm", "Brainstorm", "Generate possibilities", "fa-solid fa-brain"),
        ("edit", "Edit/Improve", "Refine existing content", "fa-solid fa-edit"),
    ]

    goal_cards = ""
    for value, label, description, icon in goals:
        goal_cards += f'''
        <a href="/prompt-wizard/step/2?goal={value}" 
           class="step-card"
           style="
               display: block;
               background: #1f222a;
               border-radius: 12px;
               padding: 1.5rem;
               text-align: center;
               text-decoration: none;
               color: inherit;
               border: 1px solid transparent;
               transition: all 0.3s ease;
               min-height: 180px;
           ">
            <i class="{icon}" style="font-size: 2rem; color: #0cc0df; margin-bottom: 1rem;"></i>
            <h3 style="margin: 0.5rem 0; color: white;">{label}</h3>
            <p style="color: #9ca3af; margin: 0;">{description}</p>
        </a>
        '''

    content = f'''
    <article>
        <header style="text-align: center; margin-bottom: 2rem;">
            <hgroup>
                <h1 style="color: white;">Step 1: What's your goal?</h1>
                <p style="color: #9ca3af;">What do you want the AI to help you with?</p>
            </hgroup>
            
            <!-- Progress indicator -->
            <div style="max-width: 800px; margin: 2rem auto;">
                <div style="height: 6px; background: #374151; border-radius: 3px; overflow: hidden;">
                    <div style="width: 16.6%; height: 100%; background: #0cc0df;"></div>
                </div>
                <div style="display: flex; justify-content: space-between; margin-top: 0.5rem; font-size: 0.9rem;">
                    <span style="color: #0cc0df; font-weight: bold;">1. Goal</span>
                    <span style="color: #6b7280;">2. Audience</span>
                    <span style="color: #6b7280;">3. Depth</span>
                    <span style="color: #6b7280;">4. Style</span>
                    <span style="color: #6b7280;">5. Tone</span>
                    <span style="color: #6b7280;">6. Prompt</span>
                </div>
            </div>
        </header>
        
        <!-- Cards grid -->
        <div style="
            display: grid;
            grid-template-columns: repeat(2, 1fr);
            gap: 1rem;
        ">
            {goal_cards}
        </div>
        
        <!-- Navigation -->
        <div style="text-align: center; margin-top: 3rem;">
            <a href="/dashboard" 
               style="
                   background: #64748b;
                   color: white;
                   padding: 0.75rem 1.5rem;
                   border-radius: 6px;
                   text-decoration: none;
                   display: inline-flex;
                   align-items: center;
                   gap: 0.5rem;
               ">
                <i class="fas fa-home"></i> Back to Dashboard
            </a>
        </div>
    </article>
    
    <!-- Hover effect CSS -->
    <style>
        .step-card:hover {{
            border-color: #0cc0df !important;
            transform: translateY(-4px) !important;
            box-shadow: 0 8px 20px rgba(12, 192, 223, 0.15) !important;
        }}
        
        /* Responsive */
        @media (max-width: 768px) {{
            .step-card {{
                min-height: 160px !important;
            }}
            
            div[style*="grid-template-columns: repeat(2, 1fr)"] {{
                grid-template-columns: 1fr !important;
            }}
        }}
    </style>
    '''

    return layout("Step 1: Goal Selection", content)



@app.get("/prompt-wizard/step/2", response_class=HTMLResponse)
async def prompt_wizard_step2(request: Request, goal: str = "explain", session: str = Cookie(default=None)):
    """Step 2: Audience selection"""
    # Auth check
    if not session:
        return RedirectResponse(f"/login?next=/prompt-wizard/step/2?goal={goal}")
    email = verify_magic_link(session, mark_used=False)
    if not email:
        return RedirectResponse("/login")

    audiences = [
        ("general", "General Public", "Anyone without specific expertise", "fa-solid fa-users"),
        ("experts", "Experts", "People with deep knowledge", "fa-solid fa-user-graduate"),
        ("students", "Students", "Learners at various levels", "fa-solid fa-graduation-cap"),
        ("business", "Business", "Professionals, clients, stakeholders", "fa-solid fa-briefcase"),
        ("technical", "Technical", "Developers, engineers, scientists", "fa-solid fa-cogs"),
        ("beginners", "Beginners", "New to the topic, need basics", "fa-solid fa-seedling"),
    ]

    audience_cards = ""
    for value, label, description, icon in audiences:
        audience_cards += f'''
        <a href="/prompt-wizard/step/3?goal={goal}&audience={value}" 
           class="step-card"
           style="
               display: block;
               background: #1f222a;
               border-radius: 12px;
               padding: 1.5rem;
               text-align: center;
               text-decoration: none;
               color: inherit;
               border: 1px solid transparent;
               transition: all 0.3s ease;
               min-height: 180px;
           ">
            <i class="{icon}" style="font-size: 2rem; color: #0cc0df; margin-bottom: 1rem;"></i>
            <h3 style="margin: 0.5rem 0; color: white;">{label}</h3>
            <p style="color: #9ca3af; margin: 0;">{description}</p>
        </a>
        '''

    # Display name
    goal_display = goal.capitalize() if goal else "Not selected"

    content = f'''
    <article>
        <header style="text-align: center; margin-bottom: 2rem;">
            <hgroup>
                <h1 style="color: white;">Step 2: Who is your audience?</h1>
                <p style="color: #9ca3af;">Who will read or use this output?</p>
            </hgroup>
            
            <!-- Progress indicator -->
            <div style="max-width: 800px; margin: 2rem auto;">
                <div style="height: 6px; background: #374151; border-radius: 3px; overflow: hidden;">
                    <div style="width: 33%; height: 100%; background: #0cc0df;"></div>
                </div>
                <div style="display: flex; justify-content: space-between; margin-top: 0.5rem; font-size: 0.9rem;">
                    <span style="color: #0cc0df;">1. Goal</span>
                    <span style="color: #0cc0df; font-weight: bold;">2. Audience</span>
                    <span style="color: #6b7280;">3. Depth</span>
                    <span style="color: #6b7280;">4. Style</span>
                    <span style="color: #6b7280;">5. Tone</span>
                    <span style="color: #6b7280;">6. Prompt</span>
                </div>
            </div>
            
            <!-- Selection display -->
            <div style="
                background: rgba(12, 192, 223, 0.1);
                border: 1px solid rgba(12, 192, 223, 0.3);
                border-radius: 8px;
                padding: 1rem;
                margin: 1rem auto;
                max-width: 600px;
                text-align: left;
            ">
                <p style="margin: 0; color: #0cc0df;"><strong style="color: white;">Selected Goal:</strong> {goal_display}</p>
            </div>
        </header>
        
        <!-- Cards grid -->
        <div style="
            display: grid;
            grid-template-columns: repeat(2, 1fr);
            gap: 1rem;
        ">
            {audience_cards}
        </div>
        
        <!-- Navigation -->
        <div style="text-align: center; margin-top: 3rem;">
            <a href="/prompt-wizard/step/1" 
               style="
                   background: #64748b;
                   color: white;
                   padding: 0.75rem 1.5rem;
                   border-radius: 6px;
                   text-decoration: none;
                   display: inline-flex;
                   align-items: center;
                   gap: 0.5rem;
               ">
                <i class="fas fa-arrow-left"></i> Back to Step 1
            </a>
        </div>
    </article>
    
    <!-- Hover effect CSS -->
    <style>
        .step-card:hover {{
            border-color: #0cc0df !important;
            transform: translateY(-4px) !important;
            box-shadow: 0 8px 20px rgba(12, 192, 223, 0.15) !important;
        }}
        
        /* Responsive */
        @media (max-width: 768px) {{
            .step-card {{
                min-height: 160px !important;
            }}
            
            div[style*="grid-template-columns: repeat(2, 1fr)"] {{
                grid-template-columns: 1fr !important;
            }}
        }}
    </style>
    '''

    return layout("Step 2: Audience Selection", content)

@app.get("/prompt-wizard/step/3", response_class=HTMLResponse)
async def prompt_wizard_step3(
    request: Request,
    goal: str = "explain",
    audience: str = "general",
    session: str = Cookie(default=None)
):
    """Step 3: Depth/Detail selection"""
    if not session:
        return RedirectResponse(f"/login?next=/prompt-wizard/step/3?goal={goal}&audience={audience}")
    email = verify_magic_link(session, mark_used=False)
    if not email:
        return RedirectResponse("/login")

    depth_levels = [
        ("quick", "Quick Answer", "Concise, to‑the‑point", "fa-solid fa-bolt"),
        ("balanced", "Balanced", "Clear explanation with examples", "fa-solid fa-scale-balanced"),
        ("comprehensive", "Comprehensive", "Step‑by‑step, includes tips & mistakes", "fa-solid fa-book"),
        ("expert", "Expert Deep Dive", "Advanced techniques, frameworks, citations", "fa-solid fa-microscope"),
    ]

    depth_cards = ""
    for value, label, description, icon in depth_levels:
        depth_cards += f'''
        <a href="/prompt-wizard/step/4?goal={goal}&audience={audience}&depth={value}" 
           class="step-card"
           style="
               display: block;
               background: #1f222a;
               border-radius: 12px;
               padding: 1.5rem;
               text-align: center;
               text-decoration: none;
               color: inherit;
               border: 1px solid transparent;
               transition: all 0.3s ease;
               min-height: 180px;
           ">
            <i class="{icon}" style="font-size: 2rem; color: #0cc0df; margin-bottom: 1rem;"></i>
            <h3 style="margin: 0.5rem 0; color: white;">{label}</h3>
            <p style="color: #9ca3af; margin: 0;">{description}</p>
        </a>
        '''

    # Display names
    goal_display = goal.capitalize() if goal else "Not selected"
    audience_display = audience.capitalize() if audience else "Not selected"

    content = f'''
    <article>
        <header style="text-align: center; margin-bottom: 2rem;">
            <hgroup>
                <h1 style="color: white;">Step 3: How detailed do you want the response?</h1>
                <p style="color: #9ca3af;">Choose the depth of the AI's answer</p>
            </hgroup>
            
            <!-- Simple progress indicator -->
            <div style="max-width: 800px; margin: 2rem auto;">
                <div style="height: 6px; background: #374151; border-radius: 3px; overflow: hidden;">
                    <div style="width: 50%; height: 100%; background: #0cc0df;"></div>
                </div>
                <div style="display: flex; justify-content: space-between; margin-top: 0.5rem; font-size: 0.9rem;">
                    <span style="color: #0cc0df;">1. Goal</span>
                    <span style="color: #0cc0df;">2. Audience</span>
                    <span style="color: #0cc0df; font-weight: bold;">3. Depth</span>
                    <span style="color: #6b7280;">4. Style</span>
                    <span style="color: #6b7280;">5. Tone</span>
                    <span style="color: #6b7280;">6. Prompt</span>
                </div>
            </div>
            
            <!-- FIXED: Selection display WITHOUT .card .secondary classes -->
            <div style="
                background: rgba(12, 192, 223, 0.1);
                border: 1px solid rgba(12, 192, 223, 0.3);
                border-radius: 8px;
                padding: 1rem;
                margin: 1rem auto;
                max-width: 600px;
                text-align: left;
            ">
                <p style="margin: 0; color: #0cc0df;"><strong style="color: white;">Selected:</strong> {goal_display} for {audience_display} audience</p>
            </div>
        </header>
        
        <!-- Simple grid -->
        <div style="
            display: grid;
            grid-template-columns: repeat(2, 1fr);
            gap: 1rem;
        ">
            {depth_cards}
        </div>
        
        <!-- Navigation -->
        <div style="text-align: center; margin-top: 3rem;">
            <a href="/prompt-wizard/step/2?goal={goal}" 
               style="
                   background: #64748b;
                   color: white;
                   padding: 0.75rem 1.5rem;
                   border-radius: 6px;
                   text-decoration: none;
                   display: inline-flex;
                   align-items: center;
                   gap: 0.5rem;
               ">
                <i class="fas fa-arrow-left"></i> Back to Step 2
            </a>
        </div>
    </article>
    
    <!-- Hover effect CSS -->
    <style>
        .step-card:hover {{
            border-color: #0cc0df !important;
            transform: translateY(-4px) !important;
            box-shadow: 0 8px 20px rgba(12, 192, 223, 0.15) !important;
        }}
        
        /* Responsive */
        @media (max-width: 768px) {{
            .step-card {{
                min-height: 160px !important;
            }}
            
            div[style*="grid-template-columns: repeat(2, 1fr)"] {{
                grid-template-columns: 1fr !important;
            }}
        }}
    </style>
    '''

    return layout("Step 3: Depth Selection", content)

@app.get("/prompt-wizard/step/4", response_class=HTMLResponse)
async def prompt_wizard_step4(
    request: Request,
    goal: str = "explain",
    audience: str = "general",
    depth: str = "balanced",
    session: str = Cookie(default=None)
):
    """Step 4: Style selection"""
    if not session:
        return RedirectResponse(f"/login?next=/prompt-wizard/step/4?goal={goal}&audience={audience}&depth={depth}")
    email = verify_magic_link(session, mark_used=False)
    if not email:
        return RedirectResponse("/login")

    styles = [
        ("direct", "Direct", "Straight to the point", "fa-solid fa-bullseye"),
        ("structured", "Structured", "Organized with headings", "fa-solid fa-layer-group"),
        ("creative", "Creative", "Imaginative, free-flowing", "fa-solid fa-paint-brush"),
        ("technical", "Technical", "Detailed with specifications", "fa-solid fa-cogs"),
        ("conversational", "Conversational", "Natural, chat-like", "fa-solid fa-comments"),
        ("step-by-step", "Step-by-Step", "Guided instructions", "fa-solid fa-stairs"),
    ]

    style_cards = ""
    for value, label, description, icon in styles:
        style_cards += f'''
        <a href="/prompt-wizard/step/5?goal={goal}&audience={audience}&depth={depth}&style={value}" 
           class="step-card"
           style="
               display: block;
               background: #1f222a;
               border-radius: 12px;
               padding: 1.5rem;
               text-align: center;
               text-decoration: none;
               color: inherit;
               border: 1px solid transparent;
               transition: all 0.3s ease;
               min-height: 180px;
           ">
            <i class="{icon}" style="font-size: 2rem; color: #0cc0df; margin-bottom: 1rem;"></i>
            <h3 style="margin: 0.5rem 0; color: white;">{label}</h3>
            <p style="color: #9ca3af; margin: 0;">{description}</p>
        </a>
        '''

    # Display names
    goal_display = goal.capitalize() if goal else "Not selected"
    audience_display = audience.capitalize() if audience else "Not selected"
    depth_display = depth.replace("-", " ").title() if depth else "Not selected"

    content = f'''
    <article>
        <header style="text-align: center; margin-bottom: 2rem;">
            <hgroup>
                <h1 style="color: white;">Step 4: What style do you prefer?</h1>
                <p style="color: #9ca3af;">How should the AI structure its response?</p>
            </hgroup>
            
            <!-- Progress indicator -->
            <div style="max-width: 800px; margin: 2rem auto;">
                <div style="height: 6px; background: #374151; border-radius: 3px; overflow: hidden;">
                    <div style="width: 66%; height: 100%; background: #0cc0df;"></div>
                </div>
                <div style="display: flex; justify-content: space-between; margin-top: 0.5rem; font-size: 0.9rem;">
                    <span style="color: #0cc0df;">1. Goal</span>
                    <span style="color: #0cc0df;">2. Audience</span>
                    <span style="color: #0cc0df;">3. Depth</span>
                    <span style="color: #0cc0df; font-weight: bold;">4. Style</span>
                    <span style="color: #6b7280;">5. Tone</span>
                    <span style="color: #6b7280;">6. Prompt</span>
                </div>
            </div>
            
            <!-- Selection display -->
            <div style="
                background: rgba(12, 192, 223, 0.1);
                border: 1px solid rgba(12, 192, 223, 0.3);
                border-radius: 8px;
                padding: 1rem;
                margin: 1rem auto;
                max-width: 600px;
                text-align: left;
            ">
                <p style="margin: 0; color: #0cc0df;">
                    <strong style="color: white;">Selected:</strong> {goal_display} for {audience_display} (Depth: {depth_display})
                </p>
            </div>
        </header>
        
        <!-- Cards grid -->
        <div style="
            display: grid;
            grid-template-columns: repeat(2, 1fr);
            gap: 1rem;
        ">
            {style_cards}
        </div>
        
        <!-- Navigation -->
        <div style="text-align: center; margin-top: 3rem;">
            <a href="/prompt-wizard/step/3?goal={goal}&audience={audience}" 
               style="
                   background: #64748b;
                   color: white;
                   padding: 0.75rem 1.5rem;
                   border-radius: 6px;
                   text-decoration: none;
                   display: inline-flex;
                   align-items: center;
                   gap: 0.5rem;
               ">
                <i class="fas fa-arrow-left"></i> Back to Step 3
            </a>
        </div>
    </article>
    
    <!-- Hover effect CSS -->
    <style>
        .step-card:hover {{
            border-color: #0cc0df !important;
            transform: translateY(-4px) !important;
            box-shadow: 0 8px 20px rgba(12, 192, 223, 0.15) !important;
        }}
        
        /* Responsive */
        @media (max-width: 768px) {{
            .step-card {{
                min-height: 160px !important;
            }}
            
            div[style*="grid-template-columns: repeat(2, 1fr)"] {{
                grid-template-columns: 1fr !important;
            }}
        }}
    </style>
    '''

    return layout("Step 4: Style Selection", content)

@app.get("/prompt-wizard/step/5", response_class=HTMLResponse)
async def prompt_wizard_step5(
    request: Request,
    goal: str = "explain",
    audience: str = "general",
    depth: str = "balanced",
    style: str = "direct",
    session: str = Cookie(default=None)
):
    """Step 5: Tone selection"""
    if not session:
        return RedirectResponse(f"/login?next=/prompt-wizard/step/5?goal={goal}&audience={audience}&depth={depth}&style={style}")
    email = verify_magic_link(session, mark_used=False)
    if not email:
        return RedirectResponse("/login")

    tones = [
        ("professional", "Professional", "Formal, business-appropriate", "fa-solid fa-suitcase"),
        ("friendly", "Friendly", "Warm, approachable, casual", "fa-solid fa-heart"),
        ("authoritative", "Authoritative", "Confident, expert-like", "fa-solid fa-crown"),
        ("enthusiastic", "Enthusiastic", "Energetic, passionate", "fa-solid fa-fire"),
        ("neutral", "Neutral", "Objective, unbiased", "fa-solid fa-scale-balanced"),
        ("humorous", "Humorous", "Funny, lighthearted", "fa-solid fa-laugh"),
    ]

    tone_cards = ""
    for value, label, description, icon in tones:
        tone_cards += f'''
        <a href="/prompt-wizard/step/6?goal={goal}&audience={audience}&depth={depth}&style={style}&tone={value}" 
           class="step-card"
           style="
               display: block;
               background: #1f222a;
               border-radius: 12px;
               padding: 1.5rem;
               text-align: center;
               text-decoration: none;
               color: inherit;
               border: 1px solid transparent;
               transition: all 0.3s ease;
               min-height: 180px;
           ">
            <i class="{icon}" style="font-size: 2rem; color: #0cc0df; margin-bottom: 1rem;"></i>
            <h3 style="margin: 0.5rem 0; color: white;">{label}</h3>
            <p style="color: #9ca3af; margin: 0;">{description}</p>
        </a>
        '''

    # Display names
    goal_display = goal.capitalize() if goal else "Not selected"
    audience_display = audience.capitalize() if audience else "Not selected"
    depth_display = depth.replace("-", " ").title() if depth else "Not selected"
    style_display = style.replace("-", " ").title() if style else "Not selected"

    content = f'''
    <article>
        <header style="text-align: center; margin-bottom: 2rem;">
            <hgroup>
                <h1 style="color: white;">Step 5: What tone should it use?</h1>
                <p style="color: #9ca3af;">The overall mood or attitude of the response</p>
            </hgroup>
            
            <!-- Progress indicator -->
            <div style="max-width: 800px; margin: 2rem auto;">
                <div style="height: 6px; background: #374151; border-radius: 3px; overflow: hidden;">
                    <div style="width: 83%; height: 100%; background: #0cc0df;"></div>
                </div>
                <div style="display: flex; justify-content: space-between; margin-top: 0.5rem; font-size: 0.9rem;">
                    <span style="color: #0cc0df;">1. Goal</span>
                    <span style="color: #0cc0df;">2. Audience</span>
                    <span style="color: #0cc0df;">3. Depth</span>
                    <span style="color: #0cc0df;">4. Style</span>
                    <span style="color: #0cc0df; font-weight: bold;">5. Tone</span>
                    <span style="color: #6b7280;">6. Prompt</span>
                </div>
            </div>
            
            <!-- Selection display -->
            <div style="
                background: rgba(12, 192, 223, 0.1);
                border: 1px solid rgba(12, 192, 223, 0.3);
                border-radius: 8px;
                padding: 1rem;
                margin: 1rem auto;
                max-width: 600px;
                text-align: left;
            ">
                <p style="margin: 0; color: #0cc0df;">
                    <strong style="color: white;">Selected:</strong> {goal_display} for {audience_display}<br>
                    <span style="font-size: 0.9em;">Depth: {depth_display} • Style: {style_display}</span>
                </p>
            </div>
        </header>
        
        <!-- Cards grid -->
        <div style="
            display: grid;
            grid-template-columns: repeat(2, 1fr);
            gap: 1rem;
        ">
            {tone_cards}
        </div>
        
        <!-- Navigation -->
        <div style="text-align: center; margin-top: 3rem;">
            <a href="/prompt-wizard/step/4?goal={goal}&audience={audience}&depth={depth}" 
               style="
                   background: #64748b;
                   color: white;
                   padding: 0.75rem 1.5rem;
                   border-radius: 6px;
                   text-decoration: none;
                   display: inline-flex;
                   align-items: center;
                   gap: 0.5rem;
               ">
                <i class="fas fa-arrow-left"></i> Back to Step 4
            </a>
        </div>
    </article>
    
    <!-- Hover effect CSS -->
    <style>
        .step-card:hover {{
            border-color: #0cc0df !important;
            transform: translateY(-4px) !important;
            box-shadow: 0 8px 20px rgba(12, 192, 223, 0.15) !important;
        }}
        
        /* Responsive */
        @media (max-width: 768px) {{
            .step-card {{
                min-height: 160px !important;
            }}
            
            div[style*="grid-template-columns: repeat(2, 1fr)"] {{
                grid-template-columns: 1fr !important;
            }}
        }}
    </style>
    '''

    return layout("Step 5: Tone Selection", content)

@app.get("/prompt-wizard/step/6", response_class=HTMLResponse)
async def prompt_wizard_step6(
    request: Request,
    goal: str = "explain",
    audience: str = "general",
    depth: str = "balanced",    # ← replaced platform with depth
    style: str = "direct",
    tone: str = "professional",
    session: str = Cookie(default=None)
):
    """Step 6: Enter your prompt"""
    if not session:
        return RedirectResponse(f"/login?next=/prompt-wizard/step/6?goal={goal}&audience={audience}&depth={depth}&style={style}&tone={tone}")
    email = verify_magic_link(session, mark_used=False)
    if not email:
        return RedirectResponse("/login")

    # Summary of selections
    selections_html = f'''
    <div class="card secondary" style="margin: 1rem 0 2rem 0;">
        <div class="grid" style="grid-template-columns: repeat(5, 1fr); gap: 0.5rem; text-align: center;">
            <div>
                <small>Goal</small><br>
                <strong>{goal.capitalize()}</strong>
            </div>
            <div>
                <small>Audience</small><br>
                <strong>{audience.capitalize()}</strong>
            </div>
            <div>
                <small>Platform</small><br>
                <strong>{depth.replace('-', ' ').title()}</strong>
            </div>
            <div>
                <small>Style</small><br>
                <strong>{style.replace('-', ' ').title()}</strong>
            </div>
            <div>
                <small>Tone</small><br>
                <strong>{tone.capitalize()}</strong>
            </div>
        </div>
    </div>
    '''

    content = f'''
    <article>
        <header style="text-align: center; margin-bottom: 2rem;">
            <hgroup>
                <h1>Step 6: Enter Your Prompt</h1>
                <p>Type your original prompt, and AI will optimize it</p>
            </hgroup>
            
            <div class="progress-container">
                <div class="progress-bar">
                    <div class="progress-fill" style="width: 100% !important;"></div>
                </div>
                <div class="progress-steps">
                    <div class="progress-step">1. Goal</div>
                    <div class="progress-step">2. Audience</div>
                    <div class="progress-step">3. Depth</div>
                    <div class="progress-step">4. Style</div>
                    <div class="progress-step">5. Tone</div>
                    <div class="progress-step active">6. Prompt</div>
                </div>
            </div>
            
            {selections_html}
        </header>
        
        <form action="/prompt-wizard/generate" method="get">
            <!-- Hidden fields to pass selections -->
            <input type="hidden" name="goal" value="{goal}">
            <input type="hidden" name="audience" value="{audience}">
            <input type="hidden" name="depth" value="{depth}">
            <input type="hidden" name="style" value="{style}">
            <input type="hidden" name="tone" value="{tone}">
            
            <div class="grid">
                <div>
                    <label for="user_prompt">
                        <h3>Your Prompt:</h3>
                        <p>Type what you'd like to ask the AI</p>
                    </label>
                    <textarea 
                        id="user_prompt" 
                        name="prompt" 
                        rows="8" 
                        placeholder="Example: 'Explain quantum computing like I'm 5' or 'Write a blog post about climate change'"
                        required
                        style="font-size: 1rem; padding: 1rem;"
                    ></textarea>
                </div>
                
                <div>
                    <h3>Tips for Great Responses:</h3>
                    <div class="card" style="height: 100%;">
                        <ul style="margin: 0; padding-left: 1.5rem;">
                            <li>Be specific about what you want</li>
                            <li>Include context when relevant</li>
                            <li>Add examples if helpful</li>
                        </ul>
                    </div>
                </div>
            </div>
            
            <div style="text-align: center; margin-top: 2rem;">
                <button type="submit" 
                        style="
                            background: #0cc0df !important;
                            color: white !important;
                            padding: 1rem 2rem;
                            font-size: 1.1rem;
                            border: none;
                            border-radius: 8px;
                            cursor: pointer;
                            display: inline-flex;
                            align-items: center;
                            justify-content: center;
                            gap: 0.5rem;
                            transition: background 0.3s;
                        ">
                    <i class="fas fa-magic"></i> Generate Optimized Prompt
                </button>
                
                <a href="/prompt-wizard/step/5?goal={goal}&audience={audience}&depth={depth}&style={style}" 
                   class="secondary" style="margin-left: 1rem;">
                    <i class="fas fa-arrow-left"></i> Back
                </a>
            </div>
        </form>
    </article>
    '''

    return layout("Step 6: Enter Your Prompt", content)

def layout(title, content):
    css = """
    <style>
        :root {
            --primary: #0cc0df;
            --primary-hover: #0aa9c3;
            --primary-focus: rgba(12, 192, 223, 0.2);
        }
        
        .grid {
            display: grid;
            grid-template-columns: repeat(2, 1fr);
            gap: 1rem;
            margin: 1rem 0;
        }

        /* Ensure card-grid uses 3 columns */
        .card-grid {
            display: grid;
            grid-template-columns: repeat(3, 1fr);
            gap: 1.5rem;
            margin: 2rem 0;
        }

        step-card {
            background: rgba(255, 255, 255, 0.05);
            border-radius: 12px;
            padding: 1.5rem;
            text-align: center;
            text-decoration: none !important;
            color: inherit;
            border: 2px solid transparent;
            transition: all 0.3s ease;
            display: flex;
            flex-direction: column;
            align-items: center;
            min-height: 220px;
            justify-content: center;
        }
        
        .step-card:hover {
            border-color: #0cc0df;
            transform: translateY(-4px);
            box-shadow: 0 8px 20px rgba(12, 192, 223, 0.15);
        }
        
        .step-card i {
            font-size: 2.5rem;
            color: #0cc0df;
            margin-bottom: 1rem;
        }

        .step-card h3 {
            margin: 0.5rem 0;
            color: white;
        }

        .step-card p {
            color: #9ca3af;
            margin: 0;
            font-size: 0.95rem;
        }
        
        .container {
            max-width: 1200px;
            margin: 0 auto;
            padding: 20px;
        }
        
        .progress-container {
            margin: 2rem 0;
        }
        
        .progress-bar {
            height: 8px;
            background: #0cc0df;
            border-radius: 4px;
            overflow: hidden;
        }
        
        .progress-fill {
            height: 100%;
            background: linear-gradient(90deg, var(--primary), #0cc0df);
            transition: width 0.5s ease;
        }
        
        .progress-steps {
            display: flex;
            justify-content: space-between;
            margin-top: 0.5rem;
            font-size: 0.85rem;
            color: #999;
        }
        
        .progress-step {
            text-align: center;
            flex: 1;
        }
        
        .progress-step.active {
            color: var(--primary);
            font-weight: bold;
        }
        
        /* Responsive adjustments */
        @media (max-width: 1024px) {
            .card-grid {
                grid-template-columns: repeat(2, 1fr);
            }
        }
        
        @media (max-width: 768px) {
            .card-grid {
                grid-template-columns: 1fr;
            }
        }
    </style>
    """
    
    return f"""
    <!DOCTYPE html>
    <html>
    <head>
        <title>{title}</title>
        <link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/@picocss/pico@2/css/pico.min.css">
        <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.4.0/css/all.min.css">
        {css}
    </head>
    <body>
        <main class="container">
            {content}
        </main>
    </body>
    </html>
    """

# ==================== PROMPT WIZARD ROUTES END ====================
# ==================== DOCUMENT WIZARD ROUTES BEGIN ================
@app.get("/test-layout")
async def test_layout():
    test_html = '''
    <div class="card-grid">
        <div class="step-card">
            <h3>Test Card</h3>
            <p>This should be styled</p>
        </div>
        <div class="step-card">
            <h3>Test Card 2</h3>
            <p>This should be styled</p>
        </div>
    </div>
    '''
    return HTMLResponse(layout("Test", test_html))

@app.get("/debug-css")
async def debug_css():
    """Raw HTML to test if CSS works"""
    html = '''
    <!DOCTYPE html>
    <html>
    <head>
        <title>CSS Test</title>
        <style>
            .card-grid {
                display: grid;
                grid-template-columns: repeat(auto-fit, minmax(250px, 1fr));
                gap: 1.5rem;
                margin: 2rem 0;
                background: red; /* Make it obvious */
            }
            .step-card {
                background: blue;
                color: white;
                padding: 2rem;
                border-radius: 12px;
            }
        </style>
    </head>
    <body>
        <h1>CSS Test</h1>
        <div class="card-grid">
            <div class="step-card">Card 1</div>
            <div class="step-card">Card 2</div>
            <div class="step-card">Card 3</div>
        </div>
    </body>
    </html>
    '''
    return HTMLResponse(html)

@app.get("/document-wizard-home")
async def home():
    content = '''
    <div style="text-align: center; padding: 4rem 0;">
        <h1 style="color: var(--primary);">
            <i class="fas fa-file-contract"></i><br>
            Document Wizard
        </h1>
        <p style="font-size: 1.25rem; color: #6b7280; max-width: 600px; margin: 1rem auto;">
            AI-powered translation of complex documents. Understand legal, medical, and technical language in plain English.
        </p>
        
        <div style="margin: 3rem 0;">
            <a href="wizard" role="button" style="padding: 1rem 2.5rem; font-size: 1.25rem; background: #0cc0df;">
                <i class="fas fa-magic"></i> Decode a Document
            </a>
        </div>
        
        <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(250px, 1fr)); gap: 1.5rem; margin: 2rem 0;">
        <div style="background: rgba(255,255,255,0.05); border-radius: 12px; padding: 1.5rem; text-align: center; border: 2px solid transparent; transition: all 0.3s ease; display: flex; flex-direction: column; align-items: center;">
            <i class="fas fa-gavel" style="font-size: 2.5rem; color: #0cc0df; margin-bottom: 1rem;"></i>
            <h3 style="margin: 0.5rem 0; color: white;">Legal Documents</h3>
            <p style="color: #9ca3af; margin: 0;">Contracts, leases, terms of service</p>
        </div>
        
        <div style="background: rgba(255,255,255,0.05); border-radius: 12px; padding: 1.5rem; text-align: center; border: 2px solid transparent; transition: all 0.3s ease; display: flex; flex-direction: column; align-items: center;">
            <i class="fas fa-heart-pulse" style="font-size: 2.5rem; color: #0cc0df; margin-bottom: 1rem;"></i>
            <h3 style="margin: 0.5rem 0; color: white;">Medical Papers</h3>
            <p style="color: #9ca3af; margin: 0;">Reports, prescriptions, instructions</p>
        </div>
        
        <div style="background: rgba(255,255,255,0.05); border-radius: 12px; padding: 1.5rem; text-align: center; border: 2px solid transparent; transition: all 0.3s ease; display: flex; flex-direction: column; align-items: center;">
            <i class="fas fa-file-signature" style="font-size: 2.5rem; color: #0cc0df; margin-bottom: 1rem;"></i>
            <h3 style="margin: 0.5rem 0; color: white;">Contracts</h3>
            <p style="color: #9ca3af; margin: 0;">Employment, service, rental agreements</p>
        </div>
        
        <div style="background: rgba(255,255,255,0.05); border-radius: 12px; padding: 1.5rem; text-align: center; border: 2px solid transparent; transition: all 0.3s ease; display: flex; flex-direction: column; align-items: center;">
            <i class="fas fa-warning" style="font-size: 2.5rem; color: #0cc0df; margin-bottom: 1rem;"></i>
            <h3 style="margin: 0.5rem 0; color: white;">Warning Labels</h3>
            <p style="color: #9ca3af; margin: 0;">Safety instructions, disclaimers</p>
        </div>
        
        <div style="background: rgba(255,255,255,0.05); border-radius: 12px; padding: 1.5rem; text-align: center; border: 2px solid transparent; transition: all 0.3s ease; display: flex; flex-direction: column; align-items: center;">
            <i class="fas fa-graduation-cap" style="font-size: 2.5rem; color: #0cc0df; margin-bottom: 1rem;"></i>
            <h3 style="margin: 0.5rem 0; color: white;">Academic Papers</h3>
            <p style="color: #9ca3af; margin: 0;">Research, studies, technical docs</p>
        </div>
        
        <div style="background: rgba(255,255,255,0.05); border-radius: 12px; padding: 1.5rem; text-align: center; border: 2px solid transparent; transition: all 0.3s ease; display: flex; flex-direction: column; align-items: center;">
            <i class="fas fa-building" style="font-size: 2.5rem; color: #0cc0df; margin-bottom: 1rem;"></i>
            <h3 style="margin: 0.5rem 0; color: white;">Government Forms</h3>
            <p style="color: #9ca3af; margin: 0;">Applications, permits, official docs</p>
        </div>
    </div>
        
        <div class="warning-box" style="max-width: 600px; margin: 3rem auto;">
            <h3 style="color: #d97706; margin-top: 0;">
                <i class="fas fa-exclamation-triangle"></i> Important Notice
            </h3>
            <p style="margin-bottom: 0;">
                This tool provides AI-assisted interpretation for educational purposes only. 
                For legal, medical, or financial decisions, always consult a qualified professional.
            </p>
        </div>
    </div>
    '''
    return HTMLResponse(layout("Home", content))

@app.get("/document-wizard")
async def document_wizard_home(request: Request):
    """Document Wizard landing page - explains what it does"""
    return templates.TemplateResponse("document_wizard_home.html", {
        "request": request,
        "title": "Document Wizard",
        "description": "AI-powered translation of legal, medical, and technical documents"
    })

@app.post("/some_route")
async def process_document():
    global analysis_queue  # Add this line
    # Now use analysis_queue
    analysis_queue.put(data)

# ========== STEP 1: DOCUMENT TYPE ==========
@app.get("/wizard")
async def step1():
    cards = [
        ("legal", "fa-gavel", "Legal Document", "Contract, lease, terms of service, agreement"),
        ("medical", "fa-heartbeat", "Medical Document", "Report, prescription, diagnosis, instructions"),
        ("contract", "fa-file-contract", "Contract/Agreement", "Employment, service, rental, purchase agreement"),
        ("financial", "fa-money-bill-wave", "Financial Document", "Loan terms, investment, insurance, tax forms"),
        ("technical", "fa-cogs", "Technical Manual", "Instructions, specifications, warranty"),
        ("government", "fa-landmark", "Government Form", "Application, permit, official document"),
        ("academic", "fa-graduation-cap", "Academic Paper", "Research, study, scientific paper"),
        ("other", "fa-file-alt", "Complex Document", "Any difficult-to-understand text"),
    ]
    
    # Generate cards with inline styles that CANNOT be overridden
    cards_html = ""
    for doc_type, icon, title, desc in cards:
        cards_html += f'''
        <div class="card-container">
            <a href="/wizard/step2?doc_type={doc_type}" 
               style="
                   display: block;
                   background: #1f222a;
                   border-radius: 12px;
                   padding: 1.5rem;
                   text-align: center;
                   text-decoration: none !important;
                   text-decoration-line: none !important;
                   color: white !important;
                   border: 2px solid transparent;
                   transition: all 0.3s ease;
                   min-height: 220px;
               ">
                <i class="fas {icon}" style="font-size: 2.5rem; color: #0cc0df; margin-bottom: 1rem; display: block;"></i>
                <h3 style="margin: 0.5rem 0; color: white; text-decoration: none !important;">{title}</h3>
                <p style="color: #9ca3af; margin: 0; text-decoration: none !important;">{desc}</p>
            </a>
        </div>
        '''
    
    # COMPLETE HTML - No external dependencies, no layout() function
    html = f'''
    <!DOCTYPE html>
    <html lang="en">
    <head>
        <meta charset="UTF-8">
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
        <title>Step 1: Document Type</title>
        <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.4.0/css/all.min.css">
        
        <style>
            /* NUCLEAR RESET - Remove ALL styles */
            * {{
                margin: 0;
                padding: 0;
                box-sizing: border-box;
            }}
            
            /* Kill ALL link styles globally */
            a, a:hover, a:focus, a:visited, a:active {{
                text-decoration: none !important;
                text-decoration-line: none !important;
                text-decoration-style: none !important;
                text-decoration-color: none !important;
                color: inherit !important;
            }}
            
            /* Remove outlines that might look like underlines */
            a:focus {{
                outline: 2px solid #0cc0df !important;
                outline-offset: 2px !important;
            }}
            
            body {{
                background: #0a0a0f;
                color: white;
                font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
                min-height: 100vh;
                padding: 20px;
            }}
            
            .container {{
                max-width: 1200px;
                margin: 0 auto;
            }}
            
            .header {{
                text-align: center;
                margin-bottom: 3rem;
            }}
            
            .header h1 {{
                color: #0cc0df;
                font-size: 2.5rem;
                margin-bottom: 0.5rem;
            }}
            
            .header p {{
                color: #6b7280;
                font-size: 1.1rem;
            }}
            
            /* GRID that will WORK */
            .cards-grid {{
                display: grid;
                grid-template-columns: repeat(3, 1fr);
                gap: 1.5rem;
                margin: 2rem 0;
            }}
            
            @media (max-width: 1024px) {{
                .cards-grid {{
                    grid-template-columns: repeat(2, 1fr);
                }}
            }}
            
            @media (max-width: 768px) {{
                .cards-grid {{
                    grid-template-columns: 1fr;
                }}
            }}
            
            /* Card hover effect */
            .card-container a:hover {{
                border-color: #0cc0df !important;
                transform: translateY(-4px) !important;
                box-shadow: 0 8px 20px rgba(12, 192, 223, 0.15) !important;
            }}
            
            /* Cancel button */
            .cancel-btn {{
                display: block;
                width: fit-content;
                margin: 3rem auto 0;
                background: #64748b;
                color: white;
                padding: 0.75rem 1.5rem;
                border-radius: 6px;
                text-decoration: none !important;
                text-align: center;
                border: none;
                font-size: 1rem;
                cursor: pointer;
            }}
            
            .cancel-btn:hover {{
                background: #475569;
            }}
            
            /* SAME NUCLEAR CSS FOR NO UNDERLINES */
            .step-card, .step-card *, .step-card:hover, .step-card:focus {{
                text-decoration: none !important;
                text-decoration-line: none !important;
            }}
            
            /* Your card styles with background color */
            .step-card {{
                background: #1f222a !important;
                /* rest of your styles... */
            }}
        </style>
    </head>
    <body>
        <!-- Test link to verify no underlines -->
        <a href="#" class="test-link">TEST: Should NOT be underlined</a>
        
        <div class="container">
            <div class="header">
                <h1>Step 1: Document Type</h1>
                <p>What type of document are you trying to understand? (Click one)</p>
            </div>
            
            <div class="cards-grid">
                {cards_html}
            </div>
            
            <a href="/" class="cancel-btn">Cancel</a>
        </div>
        
        <script>
            // Debug: Check if any links have text-decoration
            document.addEventListener('DOMContentLoaded', function() {{
                const links = document.querySelectorAll('a');
                links.forEach(link => {{
                    const style = window.getComputedStyle(link);
                    console.log('Link text-decoration:', style.textDecoration);
                    if (style.textDecoration.includes('underline')) {{
                        link.style.border = '2px solid red'; // Highlight problematic links
                    }}
                }});
            }});
        </script>
    </body>
    </html>
    '''
    
    return HTMLResponse(html)  # Don't use layout() - bypass everything

# ========== STEP 2: AUDIENCE LEVEL ==========
@app.get("/wizard/step2")
async def step2(doc_type: str = Query("legal")):
    doc_type_names = {
        "legal": "Legal Document",
        "medical": "Medical Document", 
        "contract": "Contract/Agreement",
        "financial": "Financial Document",
        "technical": "Technical Manual",
        "government": "Government Form",
        "academic": "Academic Paper",
        "other": "Complex Document"
    }
    
    # Generate the 4 level cards
    level_cards = [
        ("novice", "fa-seedling", "Novice", "Little to no experience. Explain like I'm new."),
        ("general", "fa-user", "General Public", "Basic understanding. Use everyday language."),
        ("educated", "fa-user-graduate", "Educated Layperson", "Some background. Can handle some terminology."),
        ("professional", "fa-briefcase", "Related Professional", "Work in related field. Want deeper analysis.")
    ]
    
    cards_html = ""
    for level, icon, title, desc in level_cards:
        cards_html += f'''
        <a href="/wizard/step3?doc_type={doc_type}&level={level}" 
           class="step-card"
           style="text-decoration: none !important;">
            <i class="fas {icon}"></i>
            <h3>{title}</h3>
            <p>{desc}</p>
        </a>
        '''
    
    content = f'''
    <!-- NUCLEAR CSS FOR NO UNDERLINES -->
    <style>
        /* KILL ALL UNDERLINES IN STEP 2 */
        .step-card, .step-card *, .step-card:hover, .step-card:focus {{
            text-decoration: none !important;
            text-decoration-line: none !important;
        }}
        
        /* Your card styles */
        .step-card {{
            background: #1f222a;
            border-radius: 12px;
            padding: 1.5rem;
            text-align: center;
            color: white;
            border: 2px solid transparent;
            transition: all 0.3s ease;
            display: flex;
            flex-direction: column;
            align-items: center;
            min-height: 180px;
            justify-content: center;
            text-decoration: none !important;
        }}
        
        .step-card:hover {{
            border-color: #0cc0df;
            transform: translateY(-4px);
            box-shadow: 0 8px 20px rgba(12, 192, 223, 0.15);
        }}
        
        .step-card i {{
            font-size: 2rem;
            color: #0cc0df;
            margin-bottom: 0.75rem;
        }}
        
        .step-card h3 {{
            margin: 0.5rem 0;
            color: white;
        }}
        
        .step-card p {{
            color: #9ca3af;
            margin: 0;
            font-size: 0.9rem;
        }}
        
        /* Grid for 4 cards - 2x2 layout */
        .card-grid {{
            display: grid;
            grid-template-columns: repeat(2, 1fr);
            gap: 1.5rem;
            margin: 2rem 0;
        }}
        
        @media (max-width: 768px) {{
            .card-grid {{
                grid-template-columns: 1fr;
            }}
        }}
        
        /* Info box */
        .info-box {{
            background: rgba(12, 192, 223, 0.1);
            border-left: 4px solid #0cc0df;
            padding: 1rem;
            border-radius: 4px;
            margin: 1.5rem 0;
        }}
    </style>
    
    <div class="container">
        <h1 style="text-align: center; color: #0cc0df;">Step 2: Your Knowledge Level</h1>
        <p style="text-align: center; color: #6b7280;">
            How familiar are you with {doc_type_names[doc_type].lower()}s?
        </p>
        
        <p style="text-align: center; color: #9ca3af;"><strong>Document Type:</strong> {doc_type_names[doc_type]}</p>
        
        <div class="card-grid">
            {cards_html}
        </div>
        
        <div class="info-box">
            <p style="margin: 0; color: #0cc0df;">
                <strong>Tip:</strong> Choose "Novice" for maximum plain English translation. 
                The AI will avoid all jargon and use simple analogies.
            </p>
        </div>
        
        <div style="text-align: center; margin-top: 2rem;">
            <a href="/wizard" style="background: #64748b; color: white; padding: 0.75rem 1.5rem; border-radius: 6px; text-decoration: none; display: inline-block;">
                ← Back to Step 1
            </a>
        </div>
    </div>
    '''
    return HTMLResponse(layout("Step 2: Knowledge Level", content))

# ========== STEP 3: DOCUMENT INPUT (ENHANCED) ==========
@app.get("/wizard/step3")
async def step3(
    doc_type: str = Query("legal"),
    level: str = Query("novice")
):
    print(f"📝 STEP 3 - Received doc_type: {doc_type}, level: {level}")
    
    doc_type_names = {
        "legal": "Legal Document",
        "medical": "Medical Document",
        "contract": "Contract/Agreement", 
        "financial": "Financial Document",
        "technical": "Technical Manual",
        "government": "Government Form",
        "academic": "Academic Paper",
        "other": "Complex Document"
    }
    
    level_names = {
        "novice": "Novice",
        "general": "General Public", 
        "educated": "Educated Layperson",
        "professional": "Related Professional"
    }
    
    content = f'''
    <div style="max-width: 800px; margin: 0 auto;">
    
        
        <h1 style="text-align: center; color: var(--primary);">Step 3: Add Your Document</h1>
        
        <!-- TAB NAVIGATION -->
        <div style="display: flex; border-bottom: 2px solid #374151; margin: 2rem 0;">
            <button class="tab-btn active" onclick="showTab('text-tab')" 
                    style="flex: 1; padding: 1rem; background: none; border: none; color: #0cc0df; border-bottom: 2px solid #0cc0df; cursor: pointer;">
                <i class="fas fa-paste"></i> Paste Text
            </button>
            <button class="tab-btn" onclick="showTab('upload-tab')" 
                    style="flex: 1; padding: 1rem; background: none; border: none; color: #9ca3af; cursor: pointer;">
                <i class="fas fa-upload"></i> Upload File
            </button>
            <button class="tab-btn" onclick="showTab('url-tab')" 
                    style="flex: 1; padding: 1rem; background: none; border: none; color: #9ca3af; cursor: pointer;">
                <i class="fas fa-link"></i> From URL
            </button>
        </div>
        
                <!-- TEXT TAB (default visible) -->
        <div id="text-tab" class="tab-content">
            <form action="/process" method="POST" id="documentForm">
                <input type="hidden" name="doc_type" value="{doc_type}">
                <input type="hidden" name="level" value="{level}">
                
                <div style="margin: 2rem 0;">
                    <label for="document_text">
                        <strong>Paste Document Text:</strong>
                        <p style="color: #6b7280; margin: 0.5rem 0;">
                            Copy and paste the text you want to understand (max 50,000 characters)
                        </p>
                    </label>
                    <textarea id="document_text" name="document_text" rows="12" 
                              placeholder="Paste your legal clause, medical report, contract section, or any complex text here..."
                              style="width: 100%; padding: 1rem; border: 2px solid #374151; border-radius: 0.5rem; background: rgba(255,255,255,0.05); color: white; font-family: monospace;"></textarea>
                    <div style="text-align: right; margin-top: 0.5rem;">
                        <span id="charCount" style="color: #6b7280; font-size: 0.9rem;">0/50000 characters</span>
                    </div>
                </div>
                
                <div style="margin: 2rem 0;">
                    <label for="specific_questions">
                        <strong>Specific Questions (Optional):</strong>
                        <p style="color: #6b7280; margin: 0.5rem 0;">
                            What specifically do you want to understand about this document?
                        </p>
                    </label>
                    <textarea id="specific_questions" name="specific_questions" rows="3" 
                              placeholder="• What are the hidden risks? 
• What does this medical term mean?
• What am I really agreeing to?"
                              style="width: 100%; padding: 1rem; border: 2px solid #374151; border-radius: 0.5rem; background: rgba(255,255,255,0.05); color: white;"></textarea>
                </div>
                
                <div style="text-align: center; margin: 2rem 0;">
                    <button type="submit" id="submitBtn" style="padding: 1rem 3rem; font-size: 1.2rem; background: #0cc0df; color: white; border: none; border-radius: 8px; cursor: pointer;">
                        <i class="fas fa-search"></i> Decode Document (3 tokens)
                    </button>
                </div>
            </form>
            
            <script>
            // Character counter
            document.getElementById('document_text').addEventListener('input', function(e) {{
                const count = e.target.value.length;
                document.getElementById('charCount').textContent = count + '/50000 characters';
                if (count > 50000) {{
                    e.target.value = e.target.value.substring(0, 50000);
                    document.getElementById('charCount').textContent = '50000/50000 characters (limit reached)';
                    document.getElementById('charCount').style.color = '#dc2626';
                }} else if (count > 40000) {{
                    document.getElementById('charCount').style.color = '#d97706';
                }} else {{
                    document.getElementById('charCount').style.color = '#6b7280';
                }}
            }});
            </script>
        </div>
        
                <!-- UPLOAD TAB (hidden by default) -->
        <div id="upload-tab" class="tab-content" style="display: none;">
            <div style="text-align: center; margin-bottom: 1.5rem;">
                <div style="font-size: 3rem; color: #0cc0df; margin-bottom: 0.5rem;">
                    <i class="fas fa-cloud-upload-alt"></i>
                </div>
                <h3 style="color: white;">Upload a File</h3>
                <p style="color: #9ca3af;">PDF, DOC, or TXT file (max 10MB)</p>
            </div>
            
            <form action="/process-upload" method="POST" enctype="multipart/form-data">
                <input type="hidden" name="doc_type" value="{doc_type}">
                <input type="hidden" name="level" value="{level}">
                
                <div style="margin: 1.5rem 0;">
                    <label for="file" style="color: white;"><strong>Choose File:</strong></label>
                    <input type="file" id="file" name="file" accept=".pdf,.doc,.docx,.txt" required
                           style="width: 100%; padding: 1rem; border: 2px dashed #0cc0df; border-radius: 8px; margin-top: 0.5rem; background: rgba(255,255,255,0.05); color: white;">
                </div>
                
                <div style="margin: 2rem 0;">
                    <label for="upload_questions" style="color: white;">
                        <strong>Specific Questions (Optional):</strong>
                        <p style="color: #9ca3af; margin: 0.5rem 0;">
                            What specifically do you want to understand about this document?
                        </p>
                    </label>
                    <textarea id="upload_questions" name="specific_questions" rows="3" 
                              placeholder="• What are the hidden risks? 
• What does this medical term mean?
• What am I really agreeing to?"
                              style="width: 100%; padding: 1rem; border: 2px solid #374151; border-radius: 0.5rem; background: rgba(255,255,255,0.05); color: white;"></textarea>
                </div>
                
                <div style="text-align: center;">
                    <button type="submit" style="padding: 1rem 2rem; background: #0cc0df; color: white; border: none; border-radius: 8px; font-size: 1.1rem; cursor: pointer;">
                        <i class="fas fa-search"></i> Upload & Analyze (3 tokens)
                    </button>
                    <p style="color: #9ca3af; margin-top: 0.5rem; font-size: 0.9rem;">
                        File will be processed securely on our servers
                    </p>
                </div>
            </form>
        </div>
        
                <!-- URL TAB (hidden by default) -->
        <div id="url-tab" class="tab-content" style="display: none;">
            <div style="text-align: center; margin-bottom: 1.5rem;">
                <div style="font-size: 3rem; color: #0cc0df; margin-bottom: 0.5rem;">
                    <i class="fas fa-link"></i>
                </div>
                <h3 style="color: white;">Analyze Web Page</h3>
                <p style="color: #9ca3af;">Enter a URL to analyze webpage content</p>
            </div>
            
            <form action="/process-url" method="POST" id="urlForm">
                <input type="hidden" name="doc_type" value="{doc_type}">
                <input type="hidden" name="level" value="{level}">
                
                <div style="margin: 1.5rem 0;">
                    <label for="url" style="color: white;"><strong>Web Page URL:</strong></label>
                    <input type="url" id="url" name="url" 
                           placeholder="https://example.com/terms-of-service"
                           required
                           style="width: 100%; padding: 1rem; border: 2px solid #374151; border-radius: 0.5rem; background: rgba(255,255,255,0.05); color: white; font-family: monospace;">
                    <p style="color: #9ca3af; font-size: 0.9rem; margin-top: 0.5rem;">
                        Works with most public web pages (terms of service, articles, documentation)
                    </p>
                </div>
                
                <div style="margin: 2rem 0;">
                    <label for="url_questions" style="color: white;">
                        <strong>Specific Questions (Optional):</strong>
                        <p style="color: #9ca3af; margin: 0.5rem 0;">
                            What specifically do you want to understand about this page?
                        </p>
                    </label>
                    <textarea id="url_questions" name="specific_questions" rows="3" 
                              placeholder="• What are the key requirements?
• What are my obligations?
• What rights am I giving up?"
                              style="width: 100%; padding: 1rem; border: 2px solid #374151; border-radius: 0.5rem; background: rgba(255,255,255,0.05); color: white;"></textarea>
                </div>
                
                <div style="text-align: center;">
                    <button type="submit" style="padding: 1rem 2rem; background: #0cc0df; color: white; border: none; border-radius: 8px; font-size: 1.1rem; cursor: pointer;">
                        <i class="fas fa-globe"></i> Fetch & Analyze (3 tokens)
                    </button>
                    <p style="color: #9ca3af; margin-top: 0.5rem; font-size: 0.9rem;">
                        Content will be fetched and analyzed securely
                    </p>
                </div>
            </form>
            
            <div style="background: rgba(12, 192, 223, 0.1); border-radius: 8px; padding: 1rem; margin-top: 2rem;">
                <p style="margin: 0; color: #0cc0df; font-size: 0.9rem;">
                    <i class="fas fa-info-circle"></i> 
                    <strong>Note:</strong> Some websites may block automated access. For private pages, use copy/paste instead.
                </p>
            </div>
        </div>
        
        <!-- Tab switching JavaScript -->
        <script>
        function showTab(tabId) {{
            // Hide all tabs
            document.querySelectorAll('.tab-content').forEach(tab => {{
                tab.style.display = 'none';
            }});
            // Show selected tab
            document.getElementById(tabId).style.display = 'block';
            
            // Update tab buttons
            document.querySelectorAll('.tab-btn').forEach(btn => {{
                btn.style.color = '#9ca3af';
                btn.style.borderBottom = 'none';
            }});
            event.currentTarget.style.color = '#0cc0df';
            event.currentTarget.style.borderBottom = '2px solid #0cc0df';
        }}
        </script>
    </div>
    '''
    return HTMLResponse(layout("Step 3: Document Input", content))

# ========== PROCESS (ENHANCED) ==========
@app.post("/process")
async def process_document(
    doc_type: str = Form(...),
    level: str = Form(...),
    document_text: str = Form(...),
    specific_questions: str = Form("")
):
    # Validate input
    if not document_text.strip():
        return HTMLResponse(layout("Error", '''
            <div style="text-align: center; padding: 4rem 0;">
                <h1 style="color: #dc2626;"><i class="fas fa-exclamation-triangle"></i> No Document Text</h1>
                <p>Please paste some text or upload a file.</p>
                <a href="/wizard/step3?doc_type={doc_type}&level={level}" role="button">Try Again</a>
            </div>
        '''))
    
    # Check token limit (simplified - you'll need user auth)
    # For now, assume user has tokens
    
    # Generate unique ID for this analysis
    analysis_id = str(uuid.uuid4())
    
    # Store in queue
    analysis_queue[analysis_id] = {
        "doc_type": doc_type,
        "level": level,
        "document_text": document_text[:10000],  # Limit to 10K chars
        "specific_questions": specific_questions,
        "status": "processing",
        "created_at": time.time(),
        "progress": 0.1,
        "message": "Starting analysis..."
    }
    
    # Start background task
    asyncio.create_task(process_document_background(analysis_id))
    
    # Show loading page with progress updates
    loading_content = f'''
    <!DOCTYPE html>
<html>
<head>
    <title>Analyzing Document - Document Wizard</title>
    <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.4.0/css/all.min.css">
    <style>
        body {{
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
            background: #000;
            color: #fff;
            margin: 0;
            padding: 0;
            min-height: 100vh;
            display: flex;
            align-items: center;
            justify-content: center;
        }}
        .container {{
            max-width: 600px;
            text-align: center;
            padding: 3rem;
        }}
        .spinner {{
            font-size: 4rem;
            color: #0cc0df;
            margin-bottom: 1rem;
            animation: spin 1s linear infinite;
        }}
        @keyframes spin {{
            0% {{ transform: rotate(0deg); }}
            100% {{ transform: rotate(360deg); }}
        }}
        h1 {{ color: #0cc0df; margin-bottom: 1rem; }}
        p {{ color: #9ca3af; margin-bottom: 2rem; }}
        .progress-bar {{
            width: 100%;
            height: 8px;
            background: #374151;
            border-radius: 4px;
            margin: 2rem 0;
            overflow: hidden;
        }}
        .progress {{
            height: 100%;
            background: #0cc0df;
            width: 0%;
            animation: loading 2s infinite;
            border-radius: 4px;
        }}
        @keyframes loading {{
            0% {{ width: 0%; margin-left: 0%; }}
            50% {{ width: 50%; }}
            100% {{ width: 0%; margin-left: 100%; }}
        }}
    </style>
</head>
<body>
    <div class="container">
        <div class="spinner">
            <i class="fas fa-hat-wizard"></i>
        </div>
        
        <h1>Analyzing Your Document</h1>
        <p>We're decoding your {doc_type.replace("_", " ").title()} for {level.replace("_", " ").title()} understanding</p>
        
        <div class="progress-bar">
            <div class="progress"></div>
        </div>
        
        <p id="status" style="color: #0cc0df;">Reading document and preparing analysis...</p>
        
        <div style="background: rgba(12, 192, 223, 0.1); padding: 1rem; border-radius: 8px; margin-top: 2rem;">
            <p style="margin: 0; color: #0cc0df; font-size: 0.9rem;">
                <i class="fas fa-lightbulb"></i> 
                <span id="tip">Looking for tricky language and hidden meanings...</span>
            </p>
        </div>
    </div>
    
    <script>
    const analysisId = "{analysis_id}";
    
    function checkProgress() {{
        fetch('/api/analysis-status/' + analysisId)
            .then(r => r.json())
            .then(data => {{
                if (data.status === 'complete') {{
                    window.location.href = '/result/' + analysisId;
                }} else if (data.status === 'error') {{
                    window.location.href = '/error?message=' + encodeURIComponent(data.error);
                }} else {{
                    // Update status message if available
                    if (data.message) {{
                        document.getElementById('status').textContent = data.message;
                    }}
                    // Continue polling
                    setTimeout(checkProgress, 1000);
                }}
            }})
            .catch(error => {{
                console.error('Progress check failed:', error);
                setTimeout(checkProgress, 2000);
            }});
    }}
    
    // Start polling after 1 second
    setTimeout(checkProgress, 1000);
    </script>
</body>
</html>
    '''

    return HTMLResponse(loading_content)

# Add this endpoint
@app.get("/api/analysis-status/{analysis_id}")
async def get_analysis_status(analysis_id: str):
    if analysis_id in analysis_queue:
        status = analysis_queue[analysis_id]
        # Calculate progress based on status
        progress = 0.25  # Default
        if status.get("ai_processing"):
            progress = 0.5
        if status.get("formatting"):
            progress = 0.75
        
        return {
            "status": status["status"],
            "progress": progress,
            "message": status.get("message", "Processing...")
        }
    return {"status": "not_found"}

@app.post("/process-url")
async def process_url(
    doc_type: str = Form(...),
    level: str = Form(...),
    url: str = Form(...),
    specific_questions: str = Form("")
):
    """Fetch and analyze content from a URL"""
    
    try:
        # 1. Fetch the webpage
        import requests
        from bs4 import BeautifulSoup
        
        headers = {
            'User-Agent': 'Mozilla/5.0 (Document Wizard Bot)'
        }
        
        response = requests.get(url, headers=headers, timeout=10)
        response.raise_for_status()
        
        # 2. Extract text (simple version - you might want more sophisticated extraction)
        soup = BeautifulSoup(response.content, 'html.parser')
        
        # Remove script and style elements
        for script in soup(["script", "style", "nav", "footer", "header"]):
            script.decompose()
        
        text = soup.get_text(separator='\n', strip=True)
        
        # Limit text length
        text = text[:15000]  # 15K chars max
        
        if not text.strip():
            return HTMLResponse(layout("URL Error", f"""
                <div style="text-align: center; padding: 4rem;">
                    <h1>No Text Extracted</h1>
                    <p>Could not extract readable text from {url}</p>
                    <p>Try copying the text manually and using the Paste Text option.</p>
                    <a href="/wizard/step3?doc_type={doc_type}&level={level}">Try Again</a>
                </div>
            """))
        
        # 3. Use the same process as text input
        return await process_document(
            doc_type=doc_type,
            level=level,
            document_text=text,
            specific_questions=specific_questions
        )
        
    except requests.exceptions.RequestException as e:
        return HTMLResponse(layout("URL Error", f"""
            <div style="text-align: center; padding: 4rem;">
                <h1>URL Error</h1>
                <p>Failed to fetch {url}</p>
                <p>Error: {str(e)}</p>
                <p>Make sure the URL is public and accessible.</p>
                <a href="/wizard/step3?doc_type={doc_type}&level={level}">Try Again</a>
            </div>
        """))
    
    except Exception as e:
        return HTMLResponse(layout("Error", f"""
            <div style="text-align: center; padding: 4rem;">
                <h1>Processing Error</h1>
                <p>Error: {str(e)}</p>
                <a href="/wizard/step3?doc_type={doc_type}&level={level}">Try Again</a>
            </div>
        """))

# ========== RESULT BY ID ==========
@app.get("/result/{analysis_id}")
async def show_result_by_id(analysis_id: str):
    if analysis_id not in analysis_queue:
        return HTMLResponse(layout("Result Expired", '''
            <div style="text-align: center; padding: 4rem 0;">
                <h1><i class="fas fa-hourglass-end"></i> Result Expired</h1>
                <p>This analysis result has expired or wasn't found.</p>
                <a href="/wizard" role="button">Start New Analysis</a>
            </div>
        '''))
    
    data = analysis_queue[analysis_id]
    
    if data["status"] != "complete":
        return HTMLResponse(layout("Still Processing", f'''
            <div style="text-align: center; padding: 4rem 0;">
                <h1><i class="fas fa-spinner fa-spin"></i> Still Processing</h1>
                <p>The analysis is still running. Please wait...</p>
                <meta http-equiv="refresh" content="2;url=/result/{analysis_id}">
            </div>
        '''))
    
    # Use your existing show_result logic but pass the stored data
    return await show_result_internal(
        doc_type=data["doc_type"],
        level=data["level"],
        document_text=data["document_text"],
        specific_questions=data["specific_questions"],
        ai_text=data.get("result", "No result available")
    )

# Helper function (modified from your original show_result)
async def show_result_internal(doc_type: str, level: str, document_text: str, 
                              specific_questions: str, ai_text: str):
    # This is your existing show_result logic, but using the passed ai_text
    # Copy the body of your show_result function here, but:
    # 1. Remove the TEST_MODE logic
    # 2. Use the passed ai_text parameter
    # 3. Keep all your formatting
    
    # For now, I'll give you a simplified version:
    TURQUOISE = "#0cc0df"
    
    result_content = f'''
    <div style="max-width: 800px; margin: 0 auto;">
        <div style="text-align: center; margin-bottom: 2rem;">
            <div style="font-size: 3rem; color: {TURQUOISE};">
                <i class="fas fa-file-contract"></i>
            </div>
            <h1 style="color: {TURQUOISE};">Document Analysis Complete</h1>
            <p style="color: #64748b;">
                {doc_type.replace("_", " ").title()} analyzed for {level.replace("_", " ").title()} understanding
            </p>
        </div>
        
        <div style="position: relative;">
            
            <div style="position: relative; margin: 2rem 0;">
            <div style="text-align: right; margin-bottom: 0.5rem;">
                <button onclick="copyText()" 
                        style="background: #0cc0df; color: white; border: none; padding: 0.5rem 1rem; border-radius: 4px; cursor: pointer;"
                        id="copy-btn">
                    <i class="fas fa-copy"></i> Copy
                </button>
            </div>
            
            <div id="ai-output" style="line-height: 1.6; color: #f0f0f0; background: rgba(255,255,255,0.05); border-radius: 12px; padding: 2rem; box-shadow: 0 4px 12px rgba(0,0,0,0.05);">
                {ai_text.lstrip().replace(chr(10), '<br>').replace('•', '•')}
            </div>
        </div>
        </div>

        <div style="text-align: center; margin-top: 3rem;">
            <a href="/wizard" role="button" style="margin-right: 1rem; background: {TURQUOISE}; border-color: {TURQUOISE};">
                <i class="fas fa-file-contract"></i> Analyze Another Document
            </a>
            <a href="/" role="button" style="background: #64748b; border-color: #64748b;">
                <i class="fas fa-home"></i> Dashboard
            </a>
        </div>
        
        <div style="background: #fef3c7; border: 2px solid #f59e0b; border-radius: 8px; padding: 1rem; margin-top: 2rem;">
            <p style="margin: 0; color: #d97706; font-size: 0.9rem;">
                <i class="fas fa-gavel"></i> 
                <strong>Disclaimer:</strong> This AI analysis is for educational purposes only. 
                It is NOT legal, medical, or financial advice. For important decisions, consult a qualified professional.
            </p>
        </div>

        <script>
        function copyText() {{
            const output = document.getElementById('ai-output');
            const text = output.innerText;
            
            navigator.clipboard.writeText(text).then(() => {{
                const btn = document.getElementById('copy-btn');
                btn.innerHTML = '<i class="fas fa-check"></i> Copied!';
                btn.style.background = '#10b981';
                
                setTimeout(() => {{
                    btn.innerHTML = '<i class="fas fa-copy"></i> Copy';
                    btn.style.background = '#0cc0df';
                }}, 2000);
            }}).catch(err => {{
                alert('Failed to copy. Please select and copy manually.');
            }});
        }}
        </script>
    </div>
    '''
    
    return HTMLResponse(layout("Analysis Results", result_content))

@app.post("/api/extract-text")
async def extract_text(file: UploadFile = File(...)):
    # Simple text extraction - expand based on file type
    if file.filename.endswith('.txt'):
        content = await file.read()
        return {"text": content.decode('utf-8', errors='ignore')}
    
    elif file.filename.endswith('.pdf'):
        # Use PyPDF2 or pdfplumber
        try:
            import PyPDF2
            import io
            content = await file.read()
            pdf_reader = PyPDF2.PdfReader(io.BytesIO(content))
            text = ""
            for page in pdf_reader.pages:
                text += page.extract_text() + "\n"
            return {"text": text[:20000]}  # Limit to 20K chars
        except:
            return {"error": "PDF processing failed. Try converting to text first."}
    
    elif file.filename.endswith(('.doc', '.docx')):
        # For DOCX, you might need python-docx
        return {"error": "DOC/DOCX support coming soon. Save as PDF or text first."}
    
    return {"error": "Unsupported file type"}

async def process_document_background(analysis_id: str):
    data = analysis_queue[analysis_id]
    
    client = AsyncOpenAI(
        api_key=DEEPSEEK_API_KEY,  
        base_url="https://api.deepseek.com"
    )

    try:
        # 1. Pre-process document (limit size, clean)
        text = data["document_text"][:20000]  # 20K char limit for speed
        
        # 2. Smart prompt based on doc_type and level
        prompt_templates = {
            "legal": """Analyze this legal document for a {level}. Focus on:
1. Plain English translation
2. Hidden risks or unfair clauses
3. Rights vs responsibilities
4. Actionable next steps

Keep analysis under 500 words. No markdown.""",
            
            "medical": """Analyze this medical document for a {level}. Focus on:
1. Plain English explanation
2. Medical terms translated
3. Treatment implications
4. Questions to ask doctor

Keep analysis under 500 words. No markdown."""
        }
        
        prompt = prompt_templates.get(
            data["doc_type"], 
            "Analyze this document in plain English for a {level} audience."
        ).format(level=data["level"])
        
        # 3. Call DeepSeek with timeout
        import asyncio
        try:
            # Your DeepSeek API call here
            # Add timeout
            response = await asyncio.wait_for(
                deepseek.chat.completions.create(
                    model="deepseek-chat",
                    messages=[
                        {"role": "system", "content": "You are a document analysis expert."},
                        {"role": "user", "content": f"{prompt}\n\nDOCUMENT:\n{text}"}
                    ],
                    max_tokens=1000
                ),
                timeout=30.0  # 30 second timeout
            )
            
            ai_text = response.choices[0].message.content
            
        except asyncio.TimeoutError:
            ai_text = "Analysis timed out. Document may be too complex or service busy. Try a shorter section."
        
        # 4. Store result
        data["result"] = ai_text
        data["status"] = "complete"
        
    except Exception as e:
        data["status"] = "error"
        data["error"] = str(e)

# Instead of complex parsing, use simple sections
def format_ai_response(ai_text: str, doc_type: str, level: str):
    # Just wrap in a clean div - parsing can fail
    return f'''
    <div style="background: rgba(255,255,255,0.05); border-radius: 12px; padding: 2rem; margin: 2rem 0;">
        <h3 style="color: #0cc0df; margin-top: 0;">
            <i class="fas fa-file-alt"></i> Analysis for {level.replace("_", " ").title()}
        </h3>
        <div style="line-height: 1.6; color: #f0f0f0; white-space: pre-wrap;">
            {ai_text}
        </div>
    </div>
    '''

# ========== FILE EXTRACTION API ==========
@app.post("/api/extract-text")
async def extract_text(file: UploadFile):
    try:
        # Read file content
        content = await file.read()
        
        # Handle different file types
        if file.filename.endswith('.txt') or file.content_type == 'text/plain':
            text = content.decode('utf-8', errors='ignore')
            return {"text": text[:10000]}  # Limit to 10K chars
        
        elif file.filename.endswith('.pdf') or file.content_type == 'application/pdf':
            try:
                # Try PyPDF2 first
                import PyPDF2
                import io
                pdf_reader = PyPDF2.PdfReader(io.BytesIO(content))
                text = ""
                # Limit to first 10 pages for speed
                for i, page in enumerate(pdf_reader.pages):
                    if i >= 10:  # Only first 10 pages
                        break
                    text += page.extract_text() + "\n"
                return {"text": text[:10000]}
            except Exception as e:
                # Fallback: return error
                return {"error": f"PDF extraction failed. Try converting to text first. Error: {str(e)}"}
        
        elif file.filename.endswith(('.doc', '.docx')):
            return {"error": "Word document support coming soon. Please save as PDF or text first."}
        
        else:
            return {"error": "Unsupported file type. Please upload PDF, DOC, DOCX, or TXT."}
            
    except Exception as e:
        return {"error": f"Error processing file: {str(e)}"}

@app.post("/api/extract-text")
async def extract_text(file: UploadFile):
    try:
        content = await file.read()
        
        # PDF handling with better error messages
        if file.filename.endswith('.pdf') or file.content_type == 'application/pdf':
            try:
                import PyPDF2
                import io
                
                pdf_reader = PyPDF2.PdfReader(io.BytesIO(content))
                
                # Check if PDF is encrypted
                if pdf_reader.is_encrypted:
                    return {"error": "PDF is encrypted/password protected. Please save as unencrypted PDF or copy text manually."}
                
                # Check number of pages
                if len(pdf_reader.pages) > 20:
                    return {"error": f"PDF has {len(pdf_reader.pages)} pages. Please extract the most important 1-2 pages or use a shorter document."}
                
                # Extract text
                text = ""
                for i, page in enumerate(pdf_reader.pages):
                    if i >= 10:  # Limit to first 10 pages
                        text += f"\n[Document truncated after page 10. Total pages: {len(pdf_reader.pages)}]"
                        break
                    page_text = page.extract_text()
                    if page_text:
                        text += page_text + "\n\n"
                
                if not text.strip():
                    return {"error": "PDF appears to be scanned or image-based. No text could be extracted. Try OCR software or manual typing."}
                
                return {"text": text[:15000]}  # Limit characters
                
            except ImportError:
                return {"error": "PDF library not installed. Run: pip install PyPDF2"}
            except Exception as e:
                return {"error": f"PDF processing failed: {str(e)}"}
        
        # TXT file handling
        elif file.filename.endswith('.txt') or file.content_type == 'text/plain':
            try:
                text = content.decode('utf-8', errors='ignore')
                return {"text": text[:15000]}
            except:
                return {"error": "Could not read text file. Try UTF-8 encoding."}
        
        else:
            return {"error": f"Unsupported file type: {file.filename}. Use PDF or TXT."}
            
    except Exception as e:
        return {"error": f"File processing error: {str(e)}"}

# ========== ANALYSIS STATUS API ==========
@app.get("/api/analysis-status/{analysis_id}")
async def get_analysis_status(analysis_id: str):
    if analysis_id in analysis_queue:
        data = analysis_queue[analysis_id]
        return {
            "status": data["status"],
            "progress": data.get("progress", 0.1),
            "message": data.get("message", "Processing..."),
            "error": data.get("error")
        }
    return {"status": "not_found", "error": "Analysis not found"}

# ========== BACKGROUND PROCESSING ==========
async def process_document_background(analysis_id: str):
    data = analysis_queue[analysis_id]
    
    try:
        # Update progress
        data["progress"] = 0.2
        data["message"] = "Reading document..."
        await asyncio.sleep(0.5)
        
        # Extract and clean text
        text = data["document_text"][:8000]  # Further limit for speed
        word_count = len(text.split())
        
        # Update progress
        data["progress"] = 0.4
        data["message"] = f"Analyzing {word_count} words with AI..."
        
        # Prepare prompt based on document type and level
        prompt_templates = {
            "legal": """Analyze this LEGAL document for a {level} audience. Focus on:
1. PLAIN ENGLISH TRANSLATION: What does this actually say?
2. TRICKY LANGUAGE: Watch out for these specific terms/phrases
3. YOUR RIGHTS: What you're entitled to
4. YOUR RESPONSIBILITIES: What you must do
5. RED FLAGS: Potential concerns to address
6. NEXT STEPS: Actionable advice

Keep analysis under 400 words. Use bullet points. No markdown.""",
            
            "medical": """Analyze this MEDICAL document for a {level} audience. Focus on:
1. PLAIN ENGLISH EXPLANATION: What this means for the patient
2. MEDICAL TERMS TRANSLATED: Simple definitions
3. TREATMENT IMPLICATIONS: What happens next
4. QUESTIONS TO ASK DOCTOR: Specific things to discuss
5. URGENCY LEVEL: How soon to act

Keep analysis under 400 words. Use bullet points. No markdown.""",
            
            "contract": """Analyze this CONTRACT for a {level} audience. Focus on:
1. PLAIN ENGLISH SUMMARY: What you're agreeing to
2. KEY TERMS: Important dates, amounts, deadlines
3. RISKS & PROTECTIONS: What could go wrong, what protects you
4. NEGOTIATION POINTS: What to ask for
5. TERMINATION: How to get out of it

Keep analysis under 400 words. Use bullet points. No markdown."""
        }
        
        prompt = prompt_templates.get(
            data["doc_type"],
            """Analyze this document for a {level} audience. Provide:
1. Plain English summary
2. Key points to understand
3. Actionable next steps

Keep analysis under 400 words. Use bullet points. No markdown."""
        ).format(level=data["level"])
        
        # Add specific questions if provided
        if data["specific_questions"]:
            prompt += f"\n\nSPECIFIC USER QUESTIONS:\n{data['specific_questions']}"
        
        # Add document
        prompt += f"\n\nDOCUMENT TEXT:\n{text}"
        
        # Update progress
        data["progress"] = 0.6
        data["message"] = "Processing with AI ..."
        
        # ========== API CALL SECTION ==========
        try:
            # Check for API key first
            api_key = os.getenv("DEEPSEEK_API_KEY", "")
            
            if not api_key or api_key.startswith("your-"):
                # Provide mock response
                ai_text = f"""MOCK ANALYSIS (API Key Needed)

Document Type: {data['doc_type'].title()}
Audience Level: {data['level'].title()}

KEY POINTS TO REVIEW:
1. Identify all parties involved
2. Note important dates and deadlines
3. Look for financial terms and amounts
4. Check termination conditions
5. Watch for liability clauses

NEXT STEPS:
1. Add your DeepSeek API key to .env file
2. Get a key from platform.deepseek.com
3. Restart the application for real AI analysis

This is a placeholder. Real AI analysis requires an API key."""
                data["is_mock"] = True
                
            else:
                # Real API call
                from openai import AsyncOpenAI
                
                client = AsyncOpenAI(
                    api_key=api_key,
                    base_url="https://api.deepseek.com"
                )
                
                response = await asyncio.wait_for(
                    client.chat.completions.create(
                        model="deepseek-chat",
                        messages=[
                            {"role": "system", "content": "You are a document analysis expert."},
                            {"role": "user", "content": prompt}
                        ],
                        max_tokens=800,
                        temperature=0.3
                    ),
                    timeout=25.0  # 25 second timeout
                )
                
                ai_text = response.choices[0].message.content
                data["is_mock"] = False
                
        except asyncio.TimeoutError:
            ai_text = """ANALYSIS TIMED OUT

The document was too complex or the service is busy. 

SUGGESTIONS:
1. Try a shorter section (1-2 paragraphs)
2. Focus on the specific clause you don't understand
3. Try again in a few minutes

PLAIN ENGLISH ADVICE:
For complex documents, break them into smaller parts and analyze each section separately."""
            data["is_error"] = True
            data["error_type"] = "timeout"
            
        except Exception as api_error:
            error_msg = str(api_error)
            if "401" in error_msg or "authentication" in error_msg.lower():
                ai_text = f"""API KEY ERROR: {error_msg}
                Please add your DeepSeek API key to the .env file."""
            elif "timeout" in error_msg.lower() or "timed out" in error_msg:
                ai_text = f"""ANALYSIS TIMED OUT: {error_msg}
                Try a shorter document (under 1000 words)."""
            else:
                ai_text = f"""AI SERVICE ERROR: {error_msg}
                Please try again or contact support."""
            data["is_error"] = True
            data["error_type"] = "api_error"
        
        # Update progress
        data["progress"] = 0.8
        data["message"] = "Formatting results..."
        await asyncio.sleep(0.5)
        
        # Store result
        data["result"] = ai_text
        data["status"] = "complete"
        data["progress"] = 1.0
        data["message"] = "Analysis complete!"
        
        # Clean up old analyses (keep last 100)
        if len(analysis_queue) > 100:
            # Remove oldest entries
            oldest_ids = sorted(analysis_queue.keys(), 
                              key=lambda k: analysis_queue[k].get("created_at", 0))[:50]
            for old_id in oldest_ids:
                if old_id != analysis_id:  # Keep current
                    analysis_queue.pop(old_id, None)
        
    except Exception as e:
        # This catches OTHER errors outside the main try block
        data["status"] = "error"
        data["error"] = str(e)
        data["message"] = f"System Error: {str(e)}"
        data["result"] = f"""SYSTEM ERROR

The application encountered an unexpected error:

{str(e)}

PLEASE TRY:
1. Refreshing the page
2. Using a different document
3. Contacting support if it continues"""
        
# ========== ERROR PAGE ==========
@app.get("/error")
async def error_page():
    # Your error page code here
    error_content = '''
    <div style="text-align: center; padding: 4rem 0;">
        <h1 style="color: #dc2626;"><i class="fas fa-exclamation-triangle"></i> Error</h1>
        <p>Something went wrong with the analysis.</p>
        <a href="/wizard" role="button">Try Again</a>
    </div>
    '''
    return HTMLResponse(layout("Error", error_content))

async def process_document_internal(doc_type, level, text, specific_questions):
    """Actually process document with AI instead of returning placeholder"""
    
    # Generate unique ID for this analysis
    analysis_id = str(uuid.uuid4())
    
    # Store in queue (like your other process does)
    analysis_queue[analysis_id] = {
        "doc_type": doc_type,
        "level": level,
        "document_text": text[:10000],
        "specific_questions": specific_questions,
        "status": "processing",
        "created_at": time.time(),
        "progress": 0.1,
        "message": "Starting analysis..."
    }
    
    # Start background task using your existing function
    asyncio.create_task(process_document_background(analysis_id))
    
    # Wait for completion (with timeout)
    max_wait = 60  # seconds
    wait_interval = 0.5
    
    for _ in range(int(max_wait / wait_interval)):
        await asyncio.sleep(wait_interval)
        
        if analysis_id in analysis_queue:
            data = analysis_queue[analysis_id]
            
            if data["status"] == "complete":
                # Return the actual AI result
                return {
                    "status": "complete",
                    "summary": data.get("result", "No result generated"),
                    "analysis_id": analysis_id,
                    "is_mock": data.get("is_mock", False),
                    "is_error": data.get("is_error", False)
                }
            elif data["status"] == "error":
                return {
                    "status": "error",
                    "summary": f"Analysis failed: {data.get('error', 'Unknown error')}"
                }
    
    # If we timeout
    return {
        "status": "timeout",
        "summary": "Analysis timed out. Please try a shorter document."
    }

@app.post("/process-upload")
async def process_upload(
    doc_type: str = Form(...),
    level: str = Form(...),
    file: UploadFile = File(...),
    specific_questions: str = Form("")
):
    """Process uploaded file by extracting text and using the normal flow"""
    # 1. Extract text from file
    result = await extract_text(file)
    
    if "error" in result:
        return HTMLResponse(layout("Upload Error", f"""
            <div style="text-align: center; padding: 4rem;">
                <h1>File Processing Error</h1>
                <p>{result['error']}</p>
                <a href="/wizard/step3?doc_type={doc_type}&level={level}">Try Again</a>
            </div>
        """))
    
    text = result.get("text", "")
    
    if not text:
        return HTMLResponse(layout("Upload Error", f"""
            <div style="text-align: center; padding: 4rem;">
                <h1>No Text Extracted</h1>
                <p>The file appears to be empty or couldn't be read.</p>
                <a href="/wizard/step3?doc_type={doc_type}&level={level}">Try Again</a>
            </div>
        """))
    
    # 2. Create a fake request that mimics what /process expects
    # We'll use FastAPI's RedirectResponse with POST data
    # But actually, let's just call process_document directly
    
    # First, let's check what parameters process_document needs
    # Looking at your code: async def process_document(doc_type, level, document_text, specific_questions)
    
    # Call it directly - this will trigger the same loading screen
    return await process_document(
        doc_type=doc_type,
        level=level,
        document_text=text,
        specific_questions=specific_questions
    )

# ==================== DOCUMENT WIZARD ROUTES END ====================

# 1. Frontpage
@app.get("/")
async def root(request: Request):
    return templates.TemplateResponse("frontpage.html", {"request": request})

# 2. Login
@app.get("/login")
async def login_page(request: Request):
    return templates.TemplateResponse("login.html", {"request": request})

@app.get("/login-test")
async def login_test_get():
    """Test login without form"""
    print("🔓 GET /login-test called")
    
    # Simulate what the POST route does
    email = "get-test@example.com"
    
    from shared.email_service import send_magic_link_email
    magic_link = send_magic_link_email(email)
    print(f"🔓 Magic link from GET: {magic_link}")
    
    return {"magic_link": magic_link, "email": email}

@app.post("/login")
async def login_request(email: str = Form(...)):
    print("=" * 60)
    print(f"🎯 LOGIN ROUTE ENTERED - Email: {email}")
    print("=" * 60)
    
    token = None
    
    # STEP 1: Try email service
    print(f"1️⃣ ATTEMPTING EMAIL SERVICE...")
    try:
        print(f"   Importing send_magic_link_email...")
        from shared.email_service import send_magic_link_email
        print(f"   ✅ Import successful")
        print(f"   Calling send_magic_link_email('{email}')...")
        magic_link = send_magic_link_email(email)
        print(f"   ✅ Function returned: {magic_link}")
        
        # Extract token
        if magic_link and "token=" in str(magic_link):
            token = magic_link.split("token=")[-1]
            print(f"   Extracted token: {token[:30]}...")
        else:
            token = magic_link or "unknown"
            print(f"   Using as-is token: {token[:30]}...")
            
    except ImportError as e:
        print(f"   ❌ IMPORT ERROR: {e}")
        token = f"test_{email}"
        print(f"   Created fallback token: {token}")
    except Exception as e:
        print(f"   ❌ UNEXPECTED ERROR: {type(e).__name__}: {e}")
        import traceback
        traceback.print_exc()
        token = f"error_{email}"
    
    # STEP 2: Store token
    print(f"\n2️⃣ ATTEMPTING TO STORE TOKEN...")
    if token:
        try:
            print(f"   Importing store_magic_token...")
            from shared.auth import store_magic_token
            print(f"   ✅ Import successful")
            stored = store_magic_token(email, token)
            print(f"   Storage result: {stored}")
        except Exception as e:
            print(f"   ❌ Storage failed: {e}")
    else:
        print(f"   ⚠️ No token to store")
    
    print(f"\n3️⃣ REDIRECTING TO CHECK-EMAIL PAGE")
    print("=" * 60)
    return RedirectResponse(f"/check-email?email={email}", status_code=303)

# 3. Auth
@app.get("/auth")
async def auth_callback(token: str):
    print(f"🔐 AUTH ROUTE - Token: {token[:30]}...")
    
    try:
        
        # Use mark_used=False so dashboard can also verify it
        email = verify_magic_link(token, mark_used=False)
        
        if email:
            print(f"🔐 SUCCESS! Logging in: {email}")
            response = RedirectResponse("/dashboard")
            response.set_cookie(key="session", value=token, httponly=True, secure=False)
            return response
        else:
            print(f"🔐 Token invalid or already used")
            return RedirectResponse("/login?error=invalid_token")
            
    except Exception as e:
        print(f"🔐 ERROR: {e}")
        return RedirectResponse("/login?error=exception")

# 4. Dashboard
@app.get("/dashboard")
async def dashboard(request: Request, session: str = Cookie(default=None)):
    print(f"📊 DASHBOARD - Session cookie: {session[:30] if session else 'NO COOKIE'}")
    if not session:
        return RedirectResponse("/login")
    
    # VERIFY THE SESSION TOKEN TO GET REAL USER EMAIL
    try:
        from shared.auth import verify_magic_link
        # session cookie contains the token
        email = verify_magic_link(session, mark_used=False)
        if not email:
            print(f"❌ Token verification failed")
            return RedirectResponse("/login")
        print(f"✅ Dashboard for: {email}")
    except ImportError as e:
        print(f"⚠️ shared.auth not found: {e}, using test email")
        email = "test@example.com"
    
    # GET REAL BALANCE FROM DATABASE
    try:
        from central_bank import get_balance as get_user_balance
        balance = get_user_balance(email)
        print(f"✅ User balance: {balance} tokens")
    except ImportError as e:
        print(f"⚠️ Balance module not found: {e}")
        balance = 100
    
    # DEBUG: Print apps list
    # In your dashboard function in clean_app.py
    # In clean_app.py, update apps_list:
    apps_list = [
        {"name": "Document Wizard", "cost": 4, "icon": "🖼️", "status": "ready", 
        "url": "/document-wizard-home", "description": "Create thumbnails"},
        
        {"name": "Prompt Wizard", "cost": 3, "icon": "📄", "status": "ready", 
        "url": "/prompt-wizard/intro", "description": "Process documents"},
        
        {"name": "Hook Wizard", "cost": 2, "icon": "🎣", "status": "Coming Soon", 
        "url": "#", "description": "Create hooks"},
        
        {"name": "Thumbnail Wizard", "cost": 4, "icon": "✨", "status": "Coming Soon", 
        "url": "#", "description": "Build AI prompts"},  
        
        {"name": "Script Wizard", "cost": 2, "icon": "📝", "status": "Coming Soon", 
        "url": "#", "description": "Write scripts"},
        
        {"name": "A11y Wizard", "cost": 0, "icon": "♿", "status": "Coming Soon", 
        "url": "#", "description": "Accessibility tools"},
    ]
    
    print(f"📊 Passing {len(apps_list)} apps to template")
    for app in apps_list:
        print(f"  - {app['name']}")
    
    return templates.TemplateResponse("dashboard.html", {
        "request": request,
        "user_email": email,
        "balance": balance,
        "apps": apps_list
    })

@app.get("/test-login")
async def test_login():
    response = RedirectResponse("/dashboard")
    response.set_cookie(key="session", value="test_token", httponly=True, secure=False)
    return response

@app.get("/debug-dashboard")
async def debug_dashboard():
    return {"message": "Debug endpoint works", "apps_count": len(apps_list)}

@app.get("/prompt-wizard")
async def prompt_wizard(request: Request, session: str = Cookie(default=None)):
    """Prompt Wizard main form"""
    print("🎯 /prompt-wizard route hit")
    
    if not session:
        print("  🔀 No session, redirecting to login")
        return RedirectResponse("/login?next=/prompt-wizard")
    
    from shared.auth import verify_magic_link
    email = verify_magic_link(session, mark_used=False)
    if not email:
        print("  🔀 Invalid session, redirecting to login")
        return RedirectResponse("/login")
    
    # Check balance
    try:
        from central_bank import get_user_balance
        balance = get_user_balance(email)
        print(f"  💰 User balance: {balance} tokens")
    except Exception as e:
        print(f"  ⚠️ Balance check failed: {e}")
        balance = 0
    
    print(f"  ✅ Showing form for: {email}")
    return templates.TemplateResponse("prompt_wizard.html", {
        "request": request,
        "user_email": email,
        "balance": balance
    })

@app.get("/settings")
async def settings(request: Request, session: str = Cookie(default=None)):
    if not session:
        return RedirectResponse("/login")
    
    return templates.TemplateResponse("settings.html", {"request": request})

@app.get("/logout")
async def logout():
    response = RedirectResponse("/")
    response.delete_cookie(key="session")
    return response

@app.get("/check-email")
async def check_email(request: Request, email: str):
    return templates.TemplateResponse("check_email.html", {
        "request": request,
        "email": email
    })

@app.get("/test-email-now")
async def test_email_now():
    """Test email service directly"""
    try:
        from shared.email_service import send_magic_link_email
        result = send_magic_link_email("test-now@example.com")
        return {
            "status": "success",
            "result": result,
            "result_type": type(result).__name__,
            "contains_token": "token=" in str(result)
        }
    except Exception as e:
        return {"status": "error", "error": str(e)}

@app.get("/test-email-direct")
async def test_email_direct():
    """Test email service without form complications"""
    print("🔍 DIRECT EMAIL TEST STARTING...")
    
    try:
        from shared.email_service import send_magic_link_email
        print("✅ Import successful")
        
        result = send_magic_link_email("direct-test@example.com")
        print(f"✅ Email service returned: {result}")
        
        if result and "token=" in str(result):
            token = result.split("token=")[-1]
            print(f"✅ Token extracted: {token[:30]}...")
            
            # Verify it
            from shared.auth import verify_magic_link
            email = verify_magic_link(token, mark_used=False)
            print(f"✅ Token verifies to: {email}")
        else:
            print(f"⚠️ No token in result: {result}")
            
        return {"result": str(result)[:100]}
        
    except Exception as e:
        print(f"❌ ERROR: {type(e).__name__}: {e}")
        import traceback
        traceback.print_exc()
        return {"error": str(e)}

@app.get("/test-full-flow")
async def test_full_flow():
    """Test the complete auth flow from start to finish"""
    import webbrowser
    
    print("🧪 TESTING FULL FLOW...")
    
    # 1. Create a token
    from shared.auth import create_magic_link
    test_email = "flow-test@example.com"
    token = create_magic_link(test_email)
    
    # 2. Create the auth URL
    auth_url = f"http://localhost:10000/auth?token={token}"
    print(f"🧪 Auth URL: {auth_url}")
    
    # 3. Verify it would work
    from shared.auth import verify_magic_link
    verified = verify_magic_link(token, mark_used=False)
    print(f"🧪 Token verifies to: {verified}")
    
    # 4. Offer to open it
    print(f"🧪 Open this URL in browser: {auth_url}")
    
    return {"auth_url": auth_url, "test_email": test_email}

@app.get("/test-db-persistence")
async def test_db_persistence():
    """Test if database works between requests"""
    import sqlite3
    from shared.auth import get_db_path
    
    db_path = get_db_path()
    print(f"📁 Database path: {db_path}")
    print(f"📁 File exists: {os.path.exists(db_path)}")
    
    # Connect and count
    conn = sqlite3.connect(db_path)
    c = conn.cursor()
    
    # Count tokens
    c.execute("SELECT COUNT(*) FROM magic_links")
    count = c.fetchone()[0]
    
    # List them
    c.execute("SELECT token, email, used FROM magic_links")
    rows = c.fetchall()
    
    conn.close()
    
    return {
        "db_path": db_path,
        "token_count": count,
        "tokens": [
            {"token": r[0][:30] + "...", "email": r[1], "used": r[2]}
            for r in rows
        ]
    }

# In clean_app.py, add this route (temporarily):
@app.get("/test-ping")
async def test_ping():
    return {"status": "ok", "message": "clean_app.py is working"}

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=10000)
