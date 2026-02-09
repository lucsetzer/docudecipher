# In your FastAPI route
cards_data = [
    {'doc_type': 'legal', 'icon': 'fa-gavel', 'title': 'Legal Document', 'description': 'Contract, lease, terms of service, agreement'},
    {'doc_type': 'medical', 'icon': 'fa-heartbeat', 'title': 'Medical Document', 'description': 'Report, prescription, diagnosis, instructions'},
    {'doc_type': 'contract', 'icon': 'fa-file-contract', 'title': 'Contract/Agreement', 'description': 'Employment, service, rental, purchase agreement'},
    {'doc_type': 'financial', 'icon': 'fa-money-bill-wave', 'title': 'Financial Document', 'description': 'Loan terms, investment, insurance, tax forms'},
    {'doc_type': 'technical', 'icon': 'fa-cogs', 'title': 'Technical Manual', 'description': 'Instructions, specifications, warranty'},
    {'doc_type': 'government', 'icon': 'fa-landmark', 'title': 'Government Form', 'description': 'Application, permit, official document'},
    {'doc_type': 'academic', 'icon': 'fa-graduation-cap', 'title': 'Academic Paper', 'description': 'Research, study, scientific paper'},
    {'doc_type': 'complex', 'icon': 'fa-file-alt', 'title': 'Complex Document', 'description': 'Any difficult-to-understand text'},   
]

return templates.TemplateResponse("your_template.html", {
    "request": request,
    "cards": cards_data
})