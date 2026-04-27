let currentFileId = null;
let currentChart = null;
let availableColumns = [];
let currentFilename = null;

// 🔥 DOM READY
document.addEventListener("DOMContentLoaded", () => {
    checkLogin();
    refreshDatasets();
    setInterval(refreshDatasets, 3000);
});

function checkLogin() {
    fetch("/api/me", { credentials: "same-origin" })  // ✅ FIXED: /api/me
        .then(r => {
            if (!r.ok) throw new Error("Not logged in");
            return r.json();
        })
        .then(user => {
            document.getElementById("userInfo").innerHTML = 
                `✅ Logged in as <strong>${user.username}</strong> (${user.email})`;
            
            // ✅ Show Logout button if logged in
            document.getElementById("logoutBtn").style.display = "block";
        })
        .catch(() => {
            document.getElementById("userInfo").innerHTML = "⚠️ Demo Mode";
            
            // ✅ Hide Logout button if not logged in
            document.getElementById("logoutBtn").style.display = "none";
        });
}

function refreshDatasets() {
    fetch("/api/datasets", { credentials: "same-origin" })  // ✅ FIXED: /api/datasets
        .then(r => r.json())
        .then(data => {
            console.log("📊 Datasets:", data); // DEBUG
            
            // ✅ FIXED: Backend returns flat list - filter client-side
            const rawDatasets = data.filter(d => !d.is_processed);
            const processedDatasets = data.filter(d => d.is_processed);
            
            // Raw datasets ✅ FIXED
            const rawBox = document.getElementById("rawDatasets");
            if (rawDatasets.length === 0) {
                rawBox.innerHTML = "<h4>Raw Datasets (0)</h4><div>No raw datasets</div>";
            } else {
                rawBox.innerHTML = `<h4>Raw Datasets (${rawDatasets.length})</h4>` +
                    rawDatasets.map(d => 
                        `<div style="padding:8px;border-bottom:1px solid #eee;">` +
                        `<strong>${d.filename}</strong> (${d.rows} rows)` +
                        `<button onclick="setCurrentFile('${d.id}', '${d.filename.replace(/'/g, "\\'")}')" ` +
                        `style="float:right;margin-left:10px;">Use</button></div>`
                    ).join("");
            }
            
            // Processed datasets ✅ FIXED
            const procBox = document.getElementById("processedDatasets");
            if (processedDatasets.length === 0) {
                procBox.innerHTML = "<h4>Processed Datasets (0)</h4><div>No processed datasets</div>";
            } else {
                procBox.innerHTML = `<h4>Processed Datasets (${processedDatasets.length})</h4>` +
                    processedDatasets.map(d => 
                        `<div style="padding:8px;border-bottom:1px solid #eee;">` +
                        `<strong>${d.filename}</strong> (${d.rows} rows)` +
                        `<button onclick="setCurrentFile('${d.id}', '${d.filename.replace(/'/g, "\\'")}')" ` +
                        `style="float:right;margin-left:10px;">Use</button></div>`
                    ).join("");
            }
        })
        .catch(err => {
            console.error("❌ Dataset refresh failed:", err);
        });
}

function setCurrentFile(fileId, filename) {
    currentFileId = fileId;
    currentFilename = filename;
    
    // Show selected file
    document.getElementById("selectedFileDisplay").style.display = "block";
    document.getElementById("selectedFileName").textContent = filename;
    document.getElementById("preprocessStatus").innerHTML = 
        `📂 Ready to preprocess: <strong>${filename}</strong>`;
    
    // Get columns for dropdowns
    refreshDatasets(); // Refresh to get latest columns
}

function upload() {
    const fileInput = document.getElementById("file");
    if (!fileInput.files[0]) {
        alert("❌ Please select a CSV file first");
        return;
    }
    
    const formData = new FormData();
    formData.append("file", fileInput.files[0]);
    
    const status = document.getElementById("uploadStatus");
    status.innerHTML = "⏳ Uploading...";
    status.className = "";
    
    fetch("/api/upload", {  // ✅ FIXED: /api/upload
        method: "POST",
        body: formData,
        credentials: "same-origin"
    })
    .then(r => {
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        return r.json();
    })
    .then(data => {
        currentFileId = data.file_id;
        currentFilename = data.filename;
        
        status.innerHTML = `✅ <strong>${data.filename}</strong> (${data.rows} rows, ${data.columns.length} cols)`;
        status.className = "success";
        
        // Show selected file
        document.getElementById("selectedFileDisplay").style.display = "block";
        document.getElementById("selectedFileName").textContent = data.filename;
        document.getElementById("preprocessStatus").innerHTML = 
            `📂 Ready to preprocess: <strong>${data.filename}</strong>`;
        
        fillColumnDropdowns(data.columns);
        refreshDatasets(); // ✅ Updates dataset lists
        fileInput.value = "";
    })
    .catch(err => {
        console.error("❌ Upload error:", err);
        document.getElementById("uploadStatus").innerHTML = `❌ Upload failed: ${err.message}`;
        document.getElementById("uploadStatus").className = "error";
    });
}

function preprocess() {
    if (!currentFileId) {
        alert("Please upload/select a file first");
        return;
    }
    
    const formData = new FormData();
    formData.append("file_id", currentFileId);
    formData.append("dropna", document.getElementById("dropna").checked);
    formData.append("normalize", document.getElementById("normalize").checked);
    formData.append("dedup", document.getElementById("dedup").checked);
    
    document.getElementById("preprocessStatus").innerHTML = `⏳ Preprocessing ${currentFilename}...`;
    
    fetch("/api/preprocess", {  // ✅ Note: You'll need this endpoint in backend later
        method: "POST",
        body: formData,
        credentials: "same-origin"
    })
    .then(r => r.json())
    .then(data => {
        document.getElementById("preprocessStatus").innerHTML = 
            `✅ ${currentFilename} preprocessed: ${data.rows} rows`;
        refreshDatasets(); // ✅ Updates from Raw → Processed
        if (data.columns) fillColumnDropdowns(data.columns);
    })
    .catch(err => {
        console.error(err);
        document.getElementById("preprocessStatus").innerHTML = `❌ Preprocessing failed`;
    });
}

function fillColumnDropdowns(columns) {
    const xCol = document.getElementById("xCol");
    const yCol = document.getElementById("yCol");
    
    xCol.innerHTML = '<option value="">-- Select X column --</option>';
    yCol.innerHTML = '<option value="">-- Select Y column --</option>';
    
    columns.forEach(col => {
        xCol.add(new Option(col, col));
        yCol.add(new Option(col, col));
    });
}

function generateChart() {
    const xCol = document.getElementById("xCol").value;
    const yCol = document.getElementById("yCol").value;
    const chartType = document.getElementById("chartType").value;
    
    if (!currentFileId) {
        alert("Please upload/select a file first");
        return;
    }
    if (!xCol || !yCol) {
        alert("Please select both X and Y columns");
        return;
    }
    
    document.getElementById("chartStatus").innerHTML = `⏳ Chart for ${currentFilename}...`;
    
    fetch(`/api/chart%ssssfile_id=${currentFileId}&x=${encodeURIComponent(xCol)}&y=${encodeURIComponent(yCol)}&chart_type=${chartType}`)  // ✅ FIXED: /api/chart
    .then(r => {
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        return r.json();
    })
    .then(data => {
        document.getElementById("chartStatus").innerHTML = 
            `✅ Chart ready: ${data.labels.length} data points`;
        
        if (currentChart) {
            currentChart.destroy();
        }
        
        const ctx = document.getElementById("chartCanvas").getContext("2d");
        currentChart = new Chart(ctx, {
            type: chartType,
            data: {
                labels: data.labels.slice(0, 20), // Limit for performance
                datasets: [{
                    label: `${yCol}`,
                    data: data.values.slice(0, 20),
                    borderColor: 'rgb(75, 192, 192)',
                    backgroundColor: 'rgba(75, 192, 192, 0.2)',
                    tension: 0.1,
                    fill: chartType === 'line'
                }]
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                scales: {
                    y: { beginAtZero: true }
                }
            }
        });
    })
    .catch(err => {
        console.error("Chart error:", err);
        document.getElementById("chartStatus").innerHTML = `❌ Chart failed: ${err.message}`;
    });
}

// ============================================================
// LOGOUT FUNCTION
// ============================================================
function logout() {
    fetch("/api/logout", {  // ✅ FIXED: /api/logout
        method: "POST",
        credentials: "same-origin" // Important: sends the session cookie
    })
    .then(() => {
        // Redirect to login page after successful logout
        window.location.href = "/login.html";
    })
    .catch(err => {
        console.error("Logout failed:", err);
    });
}
