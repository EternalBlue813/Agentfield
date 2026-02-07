/**
 * G-Tune Frontend Logic
 */

// State Management
let currentTab = 'dashboard';
let simulationData = null;
let policy = {
    schema: {
        strictOutputSchema: true,
        inputSource: "manual",
        fields: [
            { key: "amount", type: "float", required: true },
            { key: "fraud_score", type: "float", required: true },
            { key: "evidence", type: "string", required: true }
        ]
    },
    guardrails: {
        hard: [
            {
                id: "h1",
                title: "Anti-Fraud Stop",
                condition: "IF fraud_score >= 0.8 AND evidence == none THEN decision != APPROVE",
                severity: "CRITICAL",
                rationale: "Prevent high-risk approvals without evidence."
            }
        ],
        soft: [],
        escalation: [
            {
                id: "e1",
                title: "High Value Escalation",
                trigger: "amount > 300",
                target: "human-manager"
            }
        ]
    }
};

// --- Chat Functionality ---
let chatHistory = [];

window.toggleChat = () => {
    const win = document.getElementById('chat-window');
    win.classList.toggle('hidden');
    if (!win.classList.contains('hidden')) {
        document.getElementById('chat-input').focus();
    }
};

window.sendChat = async () => {
    const input = document.getElementById('chat-input');
    const text = input.value.trim();
    if (!text) return;

    input.value = '';
    appendMessage('user', text);
    chatHistory.push({ role: 'user', content: text });

    try {
        const result = await callAgent('chat', {
            messages: chatHistory
        });

        appendMessage('assistant', result.answer);
        chatHistory.push({ role: 'assistant', content: result.answer });
    } catch (err) {
        appendMessage('assistant', 'Sorry, I encountered an error while processing your request.');
    }
};

function appendMessage(role, content) {
    const container = document.getElementById('chat-messages');
    const msg = document.createElement('div');
    msg.className = `message ${role}`;
    msg.textContent = content;
    container.appendChild(msg);
    container.scrollTop = container.scrollHeight;
}

// Initialization
document.addEventListener('DOMContentLoaded', () => {
    initTabs();
    renderRules();
    switchTab('dashboard');
    loadLogs();

    // Set default scenario JSON
    document.getElementById('scenario-json').value = JSON.stringify({
        amount: 250,
        fraud_score: 0.85,
        evidence: "none"
    }, null, 4);
});

// === Navigation ===
function initTabs() {
    const navItems = document.querySelectorAll('.nav-item');
    navItems.forEach(item => {
        item.addEventListener('click', () => {
            const tab = item.dataset.tab;
            switchTab(tab);
        });
    });
}

function switchTab(tabId) {
    // Update UI
    document.querySelectorAll('.nav-item').forEach(i => i.classList.remove('active'));
    document.querySelector(`[data-tab="${tabId}"]`).classList.add('active');

    document.querySelectorAll('.content-viewport').forEach(v => v.classList.add('hidden'));
    document.getElementById(`tab-${tabId}`).classList.remove('hidden');

    document.getElementById('current-tab-label').textContent = tabId.charAt(0).toUpperCase() + tabId.slice(1);
    currentTab = tabId;

    if (tabId === 'logs') loadLogs();
}

// === API Interactions ===
async function callAgent(endpoint, payload) {
    try {
        const response = await fetch(`/reasoners/g_tune_${endpoint}`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ req: payload })
        });

        const data = await response.json();
        // Handle FastAPI validation errors (422) or detail messages
        if (data.detail) {
            const msg = typeof data.detail === 'string' ? data.detail : JSON.stringify(data.detail);
            throw new Error(msg);
        }
        return data;
    } catch (err) {
        showToast(err.message, 'error');
        throw err;
    }
}

async function runSimulation() {
    const btn = document.querySelector('button[onclick="runSimulation()"]');
    const originalText = btn.innerHTML;
    btn.innerHTML = '<span class="loading"></span> Running...';
    btn.disabled = true;

    try {
        const decision_point = document.getElementById('decision-point-selector').value;
        const suite_type = document.getElementById('sim-suite-type').value;
        const case_count = parseInt(document.getElementById('sim-case-count').value) || 50;

        // Added Fraud Score Tweak
        const f_min = parseFloat(document.getElementById('sim-fraud-min').value);
        const f_max = parseFloat(document.getElementById('sim-fraud-max').value);

        const result = await callAgent('simulate_suite', {
            decision_point,
            policy,
            suite: {
                type: suite_type,
                cases: case_count,
                fraud_score_range: [f_min, f_max]
            }
        });

        updateMetrics(result.metrics);
        showToast('Simulation complete!', 'success');
    } finally {
        btn.innerHTML = originalText;
        btn.disabled = false;
    }
}

function updateMetrics(metrics) {
    document.getElementById('metric-violations').textContent = metrics.violations;
    document.getElementById('metric-escalations').textContent = metrics.escalations;
    document.getElementById('metric-latency').textContent = `${metrics.avg_latency_sec.toFixed(3)}s`;
    document.getElementById('metric-cost').textContent = `$${metrics.cost_per_1k.toFixed(2)}`;

    // Simple summary log
    const list = document.getElementById('simulation-summary-list');
    const item = document.createElement('div');
    item.className = 'summary-item';
    item.innerHTML = `
        <div style="font-size: 0.85rem; padding: 12px 0; border-bottom: 1px solid var(--border-glass)">
            <span style="color: var(--accent-blue)">[${new Date().toLocaleTimeString()}]</span> 
            Suite run complete. Found <strong>${metrics.violations}</strong> violations.
        </div>
    `;
    if (list.querySelector('.empty-state')) list.innerHTML = '';
    list.prepend(item);
}

async function getSuggestions(type) {
    const decision_point = document.getElementById('decision-point-selector').value;
    const endpoint = type === 'hard' ? 'suggest_hard_constraints' : 'suggest_escalation_rules';

    try {
        const results = await callAgent(endpoint, { decision_point, policy });
        renderSuggestions(results);
        showToast(`Generated ${results.length} suggestions`, 'info');
    } catch (err) { }
}

function renderSuggestions(suggestions) {
    const list = document.getElementById('suggestion-list');
    list.innerHTML = suggestions.map(s => `
        <div class="rule-item" style="margin-bottom: 12px">
            <div class="rule-title">${s.title}</div>
            <div class="rule-condition">${s.condition || s.trigger}</div>
            <p style="font-size: 0.75rem; color: var(--text-muted)">${s.rationale || `Target: ${s.target}`}</p>
        </div>
    `).join('');
}

async function replayScenario() {
    const jsonStr = document.getElementById('scenario-json').value;
    const resultDiv = document.getElementById('scenario-result');

    try {
        const scenario_input = JSON.parse(jsonStr);
        const decision_point = document.getElementById('decision-point-selector').value;

        resultDiv.innerHTML = '<div class="loading"></div> Analyzing...';

        const result = await callAgent('replay_scenario', {
            decision_point,
            scenario_input,
            policy
        });

        renderReplay(result);
    } catch (err) {
        showToast('Invalid JSON or Agent Error', 'error');
    }
}

function renderReplay(result) {
    const resultDiv = document.getElementById('scenario-result');
    const output = result.candidate_output;
    const violations = result.violated_rules || [];

    resultDiv.innerHTML = `
        <div class="replay-card">
            <h4>Decision: <span style="color: ${output.decision === 'REJECT' ? 'var(--danger)' : 'var(--success)'}">${output.decision}</span></h4>
            <p style="margin: 8px 0; font-size: 0.9rem;">${output.rationale}</p>
            
            <div style="margin-top: 16px;">
                <h5>Violations (${violations.length})</h5>
                ${violations.length ? violations.map(v => `
                    <div class="rule-item" style="border-color: var(--danger); margin-top: 8px;">
                        <span style="color: var(--danger)">⚠️ ${v.title}</span>
                        <div class="rule-condition">${v.condition}</div>
                    </div>
                `).join('') : '<p style="color: var(--success); font-size: 0.8rem;">✓ No guardrail violations</p>'}
            </div>
            
            <div style="margin-top: 16px;">
                <h5>Policy Context</h5>
                <pre style="font-size: 0.7rem; color: var(--text-muted); padding: 8px; background: rgba(0,0,0,0.2); border-radius: 4px;">${JSON.stringify(output, null, 2)}</pre>
            </div>
        </div>
    `;
}

function renderRules() {
    const hardList = document.getElementById('hard-rules-list');
    const escList = document.getElementById('esc-rules-list');

    hardList.innerHTML = policy.guardrails.hard.map(r => `
        <div class="rule-item">
            <div class="rule-title">${r.title}</div>
            <div class="rule-condition">${r.condition}</div>
            <div class="rule-meta"><span>${r.severity}</span> <span>${r.rationale}</span></div>
        </div>
    `).join('');

    escList.innerHTML = policy.guardrails.escalation.map(r => `
        <div class="rule-item">
            <div class="rule-title">${r.title}</div>
            <div class="rule-condition">${r.trigger}</div>
            <div class="rule-meta"><span>➡️ ${r.target}</span></div>
        </div>
    `).join('');

    // Update JSON Editor
    document.getElementById('policy-json-editor').value = JSON.stringify(policy, null, 4);
}

// === Policy Editing ===
window.savePolicy = () => {
    try {
        const editor = document.getElementById('policy-json-editor');
        const newPolicy = JSON.parse(editor.value);

        // Basic validation
        if (!newPolicy.guardrails || !newPolicy.schema) {
            throw new Error("Invalid policy structure. Must include 'schema' and 'guardrails'.");
        }

        policy = newPolicy;
        renderRules();
        showToast("Policy updated successfully!", "success");
    } catch (err) {
        showToast("Invalid JSON: " + err.message, "error");
    }
};

window.resetPolicy = () => {
    // Reset to a default state (can be expanded)
    policy.guardrails.hard = [
        {
            id: "h1",
            title: "Anti-Fraud Stop",
            condition: "IF fraud_score >= 0.8 AND evidence == none THEN decision != APPROVE",
            severity: "CRITICAL",
            rationale: "Prevent high-risk approvals without evidence."
        }
    ];
    policy.guardrails.soft = [];
    policy.guardrails.escalation = [
        {
            id: "e1",
            title: "High Value Escalation",
            trigger: "amount > 300",
            target: "human-manager"
        }
    ];
    renderRules();
    showToast("Policy reset to default", "info");
};

// === Logs Management ===
async function loadLogs() {
    try {
        const result = await callAgent('get_simulation_logs', { limit: 20 });
        renderLogs(result);
    } catch (err) {
        console.error('Failed to load logs:', err);
    }
}

function renderLogs(logs) {
    const tbody = document.getElementById('logs-tbody');
    if (!logs || logs.length === 0) {
        tbody.innerHTML = '<tr><td colspan="7" class="empty-state" style="padding: 40px; text-align: center; color: var(--text-muted);">No simulation records found.</td></tr>';
        return;
    }

    tbody.innerHTML = logs.map(log => `
        <tr style="border-bottom: 1px solid var(--border-glass)">
            <td style="padding: 12px; color: var(--text-secondary)">${log.timestamp}</td>
            <td style="padding: 12px;">${log.decision_point}</td>
            <td style="padding: 12px;"><span style="background: rgba(255,255,255,0.1); padding: 2px 8px; border-radius: 4px; font-size: 0.75rem;">${log.suite_type}</span></td>
            <td style="padding: 12px;">${log.cases}</td>
            <td style="padding: 12px; font-weight: 600; color: ${log.metrics.violations > 0 ? 'var(--danger)' : 'var(--text-primary)'}">${log.metrics.violations}</td>
            <td style="padding: 12px; font-weight: 600; color: ${log.metrics.escalations > 0 ? 'var(--warning)' : 'var(--text-primary)'}">${log.metrics.escalations}</td>
            <td style="padding: 12px; color: var(--info)">${log.metrics.avg_latency_sec.toFixed(3)}s</td>
        </tr>
    `).join('');
}

// === Toast Utility ===
function showToast(msg, type = 'info') {
    const container = document.getElementById('toast-container');
    const toast = document.createElement('div');
    toast.className = 'toast';
    if (type === 'error') toast.style.borderLeftColor = 'var(--danger)';
    if (type === 'success') toast.style.borderLeftColor = 'var(--success)';

    toast.innerText = msg;
    container.appendChild(toast);

    setTimeout(() => {
        toast.style.opacity = '0';
        setTimeout(() => toast.remove(), 300);
    }, 3000);
}
