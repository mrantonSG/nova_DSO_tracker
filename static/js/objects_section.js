(function() {
    'use strict';

    function normalizeObjectNameJS(name) {
        if (!name) return null;
        let nameStr = String(name).trim().toUpperCase();
        let match;

        // --- 1. Fix known "corrupt" or non-canonical inputs ---
        // This list now mirrors the final Python repair script and normalizer.

        // SH 2-155 -> SH2155 (Fix: SH2 + 1 or more digits)
        match = nameStr.match(/^(SH2)(\d+)$/);
        if (match) return `SH 2-${match[2]}`;

        // --- THIS IS NEW (Fix Bug 2) ---
        // SH 2-155 -> SH2-155 (Unifies dash-only format)
        match = nameStr.match(/^(SH2)-(\d+)$/);
        if (match) return `SH 2-${match[2]}`;
        // --- END OF NEW RULE ---

        // NGC 1976 -> NGC1976 (Fix: NGC + 1 or more digits)
        match = nameStr.match(/^(NGC)(\d+)$/);
        if (match) return `NGC ${match[2]}`;

        // VDB 1 -> VDB1
        match = nameStr.match(/^(VDB)(\d+)$/);
        if (match) return `VDB ${match[2]}`;

        // GUM 16 -> GUM16
        match = nameStr.match(/^(GUM)(\d+)$/);
        if (match) return `GUM ${match[2]}`;

        // TGU H1867 -> TGUH1867
        match = nameStr.match(/^(TGUH)(\d+)$/);
        if (match) return `TGU H${match[2]}`;

        // LHA 120-N 70 -> LHA120N70
        match = nameStr.match(/^(LHA)(\d+)(N)(\d+)$/); /* FIXED REGEX HERE */
        if (match) return `LHA ${match[2]}-N ${match[4]}`; /* FIXED REPLACEMENT HERE */

        // SNR G180.0-01.7 -> SNRG180.001.7
        match = nameStr.match(/^(SNRG)(\d+\.\d+)(\d+\.\d+)$/);
        if (match) return `SNR G${match[2]}-${match[3]}`;

        // CTA 1 -> CTA1
        match = nameStr.match(/^(CTA)(\d+)$/);
        if (match) return `CTA ${match[2]}`;

        // HB 3 -> HB3
        match = nameStr.match(/^(HB)(\d+)$/);
        if (match) return `HB ${match[2]}`;

        // PN ARO 121 -> PNARO121
        match = nameStr.match(/^(PNARO)(\d+)$/);
        if (match) return `PN ARO ${match[2]}`;

        // LIESTO 1 -> LIESTO1
        match = nameStr.match(/^(LIESTO)(\d+)$/);
        if (match) return `LIESTO ${match[2]}`;

        // PK 081-14.1 -> PK08114.1
        match = nameStr.match(/^(PK)(\d+)(\d{2}\.\d+)$/);
        if (match) return `PK ${match[2]}-${match[3]}`;

        // PN G093.3-02.4 -> PNG093.302.4
        match = nameStr.match(/^(PNG)(\d+\.\d+)(\d+\.\d+)$/);
        if (match) return `PN G${match[2]}-${match[3]}`;

        // WR 134 -> WR134
        match = nameStr.match(/^(WR)(\d+)$/);
        if (match) return `WR ${match[2]}`;

        // ABELL 21 -> ABELL21
        match = nameStr.match(/^(ABELL)(\d+)$/);
        if (match) return `ABELL ${match[2]}`;

        // BARNARD 33 -> BARNARD33
        match = nameStr.match(/^(BARNARD)(\d+)$/);
        if (match) return `BARNARD ${match[2]}`;

        // --- 2. Fix simple space removal (M, IC) ---
        // This rule handles user input like "M 42"

        // --- THIS IS CORRECTED (Fix Bug 1) ---
        match = nameStr.match(/^(M)\s+(.*)$/);
        if (match) {
            const prefix = match[1];
            // Remove all spaces from the number part
            const numberPart = match[2].replace(/\s+/g, '');
            return prefix + numberPart;
        }

        // --- 3. Default Fallback ---
        // For names that are already correct (e.g., "M42", "NGC 1976", "BARNARD 33")
        // just collapse multiple spaces into one.
        return nameStr.replace(/\s+/g, ' ');
    }

    /**
     * Parse a range filter expression.
     * Supports: "15" (exact), "<15" (less than), ">5" (greater than), ">5 <30" (range)
     * Returns: { min: null|number, max: null|number } or null if empty/invalid
     */
    function parseRangeFilter(str) {
        if (!str || str.trim() === '') return null;

        str = str.trim();
        const result = { min: null, max: null };

        // Match all <value and >value patterns
        const lessThanMatches = str.match(/<\s*([\d.]+)/g);
        const greaterThanMatches = str.match(/>\s*([\d.]+)/g);

        if (lessThanMatches) {
            lessThanMatches.forEach(match => {
                const val = parseFloat(match.replace(/<\s*/, ''));
                if (!isNaN(val)) {
                    result.max = val;
                }
            });
        }

        if (greaterThanMatches) {
            greaterThanMatches.forEach(match => {
                const val = parseFloat(match.replace(/>\s*/, ''));
                if (!isNaN(val)) {
                    result.min = val;
                }
            });
        }

        // If no operators found, treat as plain number (exact match or default behavior)
        if (!lessThanMatches && !greaterThanMatches) {
            const plainNum = parseFloat(str);
            if (!isNaN(plainNum)) {
                // For plain numbers without operators, we'll use equality-ish behavior
                // But historically Mag was "<" and Size was ">", so we keep that convention
                // Actually, let's just treat plain numbers as "equals approximately"
                // For better UX, let's not set any filter for plain numbers
                // User should use explicit operators
                // Or we can infer from context - but let's just return null for plain numbers
                // to indicate "no filter" unless they use operators
                // Actually, let's support plain numbers as "exact" for simplicity
                result.exact = plainNum;
            }
        }

        // Return null if no valid constraints were parsed
        if (result.min === null && result.max === null && !result.exact) {
            return null;
        }

        return result;
    }

    /**
     * Check if a numeric value passes a range filter.
     */
    function matchesRangeFilter(value, filter) {
        if (!filter) return true;

        // Handle exact match (for plain numbers without operators)
        if (filter.exact !== undefined) {
            return Math.abs(value - filter.exact) < 0.01;
        }

        // Handle range constraints
        if (filter.min !== null && value <= filter.min) return false;
        if (filter.max !== null && value >= filter.max) return false;

        return true;
    }

    // --- Sub-tab management ---
    function showObjectSubTab(tabName) {
        // Hide all content
        document.querySelectorAll('#objects-tab-content .detail-tab-content').forEach(tab => tab.classList.remove('active'));
        // Deactivate all buttons
        document.querySelectorAll('#objects-tab-content .detail-tab-button').forEach(button => button.classList.remove('active'));

        // Show selected content
        const contentEl = document.getElementById(tabName + '-object-subtab');
        if (contentEl) {
            contentEl.classList.add('active');
        }

        // Activate selected button
        const buttonEl = document.querySelector(`#objects-tab-content .detail-tab-button[data-tab="${tabName}"]`);
        if (buttonEl) {
            buttonEl.classList.add('active');
        }

        // Save choice
        localStorage.setItem('activeObjectSubTab', tabName);
        // When the 'manage' tab is shown, run the filter to update the count.
        if (tabName === 'manage' && typeof filterObjectsList === 'function') {
            filterObjectsList();
        }
    }

    // --- All moved/self-contained object JS ---
    function filterObjectsList() {
        // 1. Get filter values
        const filterId = document.getElementById('object-filter-id').value.toLowerCase();
        const filterName = document.getElementById('object-filter-name').value.toLowerCase();
        const filterCon = document.getElementById('object-filter-con').value.toLowerCase();
        const filterType = document.getElementById('object-filter-type').value.toLowerCase();
        const filterShared = document.getElementById('object-filter-shared').value;
        const filterSource = document.getElementById('object-filter-source').value.toLowerCase();

        // --- NEW: Get Notes Filter ---
        const filterNotes = document.getElementById('object-filter-notes').value.toLowerCase();

        // Numerical Filters - parse range expressions like <15, >5, >5 <30
        const filterMagStr = document.getElementById('object-filter-mag').value.trim();
        const filterSizeStr = document.getElementById('object-filter-size').value.trim();
        const filterMag = parseRangeFilter(filterMagStr);
        const filterSize = parseRangeFilter(filterSizeStr);

        // Debug logging
        if (filterMagStr || filterSizeStr) {
            console.log('Range filters:', { filterMagStr, filterMag, filterSizeStr, filterSize });
        }

        // 2. Get all object blocks
        const objectBlocks = document.querySelectorAll('.objects-list .object-grid-container');

        // Counter Logic
        let visibleCount = 0;
        const totalCount = objectBlocks.length;

        // 3. Loop through each block and check
        objectBlocks.forEach(block => {
            let show = true;

            // Find the values within this block
            const objectIdEl = block.querySelector('.object-id strong');
            const nameInputEl = block.querySelector('input[id^="name_"]');
            const conInputEl = block.querySelector('input[id^="constellation_"]');
            const typeInputEl = block.querySelector('input[id^="type_"]');
            const sharedIndicator = block.querySelector('.shared-indicator');
            const sourceBadge = block.querySelector('.catalog-source-badge');

            // --- NEW: Find the Private Notes Hidden Input ---
            // Matches input IDs like "project_M42_hidden"
            const notesInput = block.querySelector('input[id^="project_"][id$="_hidden"]');

            const objectId = objectIdEl ? objectIdEl.textContent.toLowerCase() : '';
            const name = nameInputEl ? nameInputEl.value.toLowerCase() : '';
            const con = conInputEl ? conInputEl.value.toLowerCase() : '';
            const type = typeInputEl ? typeInputEl.value.toLowerCase() : '';

            // --- NEW: Get Notes Content ---
            // We search the value directly. Since Trix saves HTML, this will search the text
            // (and technically html tags, but that is usually fine for this purpose).
            const notesContent = notesInput ? notesInput.value.toLowerCase() : '';

            // Numerical Values
            const magInput = block.querySelector('input[id^="magnitude_"]');
            const sizeInput = block.querySelector('input[id^="size_"]');
            const magVal = magInput && magInput.value ? parseFloat(magInput.value) : 999;
            const sizeVal = sizeInput && sizeInput.value ? parseFloat(sizeInput.value) : 0;

            let sharedStatus = 'private';
            if (sharedIndicator) {
                const indicatorText = sharedIndicator.textContent.toLowerCase();
                if (indicatorText.includes('imported')) sharedStatus = 'imported';
                else if (indicatorText.includes('shared')) sharedStatus = 'shared';
            }
            const source = sourceBadge ? sourceBadge.textContent.toLowerCase() : '';

            const enabledInput = block.querySelector('input[name^="enabled_"]');
            const isEnabled = enabledInput ? enabledInput.value === 'on' : true;

            const activeProjectInput = block.querySelector('input[name^="active_project_"]');
            const isActiveProject = activeProjectInput ? activeProjectInput.checked : false;

            // 4. Apply filters
            if (filterId && !objectId.includes(filterId)) show = false;
            if (show && filterName && !name.includes(filterName)) show = false;
            if (show && filterCon && !con.includes(filterCon)) show = false;
            if (show && filterType && !type.includes(filterType)) show = false;

            // --- NEW: Check Notes ---
            if (show && filterNotes) {
                if (filterNotes === '*') {
                    // Wildcard: Show only if notes are NOT empty
                    if (!notesContent || notesContent.trim() === '') show = false;
                } else {
                    // Standard search
                    if (!notesContent.includes(filterNotes)) show = false;
                }
            }

            if (show && filterShared !== 'all') {
                if (filterShared === 'disabled') {
                    if (isEnabled) show = false;
                } else if (filterShared === 'enabled') {
                    if (!isEnabled) show = false;
                } else if (filterShared === 'active_project') {
                    if (!isActiveProject) show = false;
                } else if (sharedStatus !== filterShared) {
                    show = false;
                }
            }

            if (show && filterSource) {
                if (filterSource.startsWith('=')) {
                    // Exact match: check if source equals the search term (minus the '=')
                    if (source !== filterSource.substring(1)) show = false;
                } else {
                    // Standard fuzzy match
                    if (!source.includes(filterSource)) show = false;
                }
            }
            // Apply range filters using the new range filter logic
            if (show && filterMag !== null && !matchesRangeFilter(magVal, filterMag)) show = false;
            if (show && filterSize !== null && !matchesRangeFilter(sizeVal, filterSize)) show = false;

            // 5. Show or hide
            block.style.display = show ? '' : 'none';

            if (show) visibleCount++;
        });

        // Update Display
        const countDisplay = document.getElementById('object-count-display');
        if (countDisplay) {
            if (visibleCount === totalCount) {
                countDisplay.textContent = window.t('showing_objects', { count: totalCount });
            } else {
                countDisplay.textContent = window.t('showing_objects_of', { shown: visibleCount, total: totalCount });
            }
        }
    }

    function parseRAToDecimal(raStr) {
        raStr = String(raStr).trim();
        if (!isNaN(raStr) && !raStr.match(/[:\s]/)) {
            return parseFloat(raStr);
        }
        const parts = raStr.replace(/:/g, ' ').split(/\s+/).filter(Boolean);
        const h = parseFloat(parts[0]) || 0;
        const m = parseFloat(parts[1]) || 0;
        const s = parseFloat(parts[2]) || 0;
        return (h + m/60 + s/3600);
    }

    function parseDecToDecimal(decStr) {
        decStr = String(decStr).trim();
        if (!isNaN(decStr) && !decStr.match(/[:\s]/)) {
            return parseFloat(decStr);
        }
        const sign = decStr.startsWith('-') ? -1 : 1;
        const parts = decStr.replace(/^-|\+/, '').replace(/:/g, ' ').split(/\s+/).filter(Boolean);
        const d = parseFloat(parts[0]) || 0;
        const m = parseFloat(parts[1]) || 0;
        const s = parseFloat(parts[2]) || 0;
        return sign * (d + m/60 + s/3600);
    }

    // --- Bulk Action Functions ---

    function updateSelectionCount() {
        const count = document.querySelectorAll('.bulk-select-checkbox:checked').length;
        document.getElementById('selection-count').textContent = `${count} ${window.t('selected')}`;
    }

    // Attach listener to checkbox changes dynamically
    document.addEventListener('change', function(e) {
        if (e.target.classList.contains('bulk-select-checkbox')) {
            updateSelectionCount();
        }
    });

    // --- Close Duplicates Modal ---
    document.addEventListener('click', (e) => {
        // Only close if clicking the backdrop directly or close button, NOT merge buttons
        if (e.target.matches('[data-action="close-duplicates-modal"]')) {
            e.preventDefault();
            e.stopPropagation();
            const modalEl = document.getElementById('duplicates-modal');
            if (modalEl) {
                modalEl.classList.remove('is-visible');
            }
        }
    }, true); // Use capture phase

    // --- Event Delegation for Click Actions ---
    document.addEventListener('click', function(e) {
        const actionBtn = e.target.closest('[data-action]');
        if (!actionBtn) return;

        const action = actionBtn.dataset.action;

        switch (action) {
            case 'activate-lazy-trix':
                e.preventDefault();
                activateLazyTrix(actionBtn, actionBtn.dataset.inputId, actionBtn.dataset.placeholder);
                break;
            case 'merge-objects':
                e.preventDefault();
                mergeObjects(actionBtn.dataset.keepId, actionBtn.dataset.mergeId, actionBtn.dataset.rowId);
                break;
            case 'ignore-duplicate':
                e.preventDefault();
                ignoreDuplicate(actionBtn.dataset.nameA, actionBtn.dataset.nameB, actionBtn.dataset.rowId);
                break;
            case 'open-duplicates':
                e.preventDefault();
                openDuplicateChecker();
                break;
            case 'open-import-conflicts':
                e.preventDefault();
                fetchAndRenderImportConflicts();
                break;
            case 'close-duplicates-modal':
                e.preventDefault();
                e.stopPropagation(); // Prevent event from bubbling
                const modalEl = document.getElementById('duplicates-modal');
                if (modalEl) {
                    modalEl.classList.remove('is-visible');
                }
                break;
            case 'save-object':
                e.preventDefault();
                const objectId = actionBtn.dataset.objectId;
                if (typeof saveObjectData === 'function') {
                    saveObjectData(actionBtn, objectId);
                }
                break;
            case 'select-all-visible':
                e.preventDefault();
                selectAllVisibleObjects();
                break;
            case 'deselect-all':
                e.preventDefault();
                deselectAllObjects();
                break;
            case 'bulk-enable':
                e.preventDefault();
                executeBulkAction('enable');
                break;
            case 'bulk-disable':
                e.preventDefault();
                executeBulkAction('disable');
                break;
            case 'bulk-delete':
                e.preventDefault();
                executeBulkAction('delete');
                break;
            case 'bulk-fetch-details':
                e.preventDefault();
                executeBulkFetchDetails();
                break;
            case 'filter-objects':
                // Triggered on input/change events
                if (typeof filterObjectsList === 'function') {
                    filterObjectsList();
                }
                break;
            case 'trigger-file-input':
                e.preventDefault();
                const inputId = actionBtn.dataset.targetId;
                const inputEl = document.getElementById(inputId);
                if (inputEl) inputEl.click();
                break;
            case 'preview-object-image':
                e.preventDefault();
                if (actionBtn.src) openObjectImageLightbox(actionBtn.src);
                break;
            case 'close-object-image-lightbox':
                e.preventDefault();
                if (objectImageLightboxController) objectImageLightboxController.close();
                break;
        }
    });

    // --- Event Delegation for Input/Change Events ---
    document.addEventListener('input', function(e) {
        if (e.target.matches('.obj-image-url-input')) {
            debounceObjectThumbPreview(e.target);
        }
        if (e.target.matches('.obj-description-textarea')) {
            autoResizeDescriptionTextarea(e.target);
        }
        const actionBtn = e.target.closest('[data-action]');
        if (!actionBtn) return;
        const action = actionBtn.dataset.action;
        if (action === 'filter-objects' && typeof filterObjectsList === 'function') {
            filterObjectsList();
        }
    });

    // --- Inspiration image thumbnail preview ---
    const _thumbPreviewDebounceTimers = {};
    function debounceObjectThumbPreview(inputEl) {
        const key = inputEl.id;
        clearTimeout(_thumbPreviewDebounceTimers[key]);
        _thumbPreviewDebounceTimers[key] = setTimeout(function() {
            updateObjectThumbPreview(inputEl);
        }, 300);
    }

    function updateObjectThumbPreview(inputEl) {
        const targetId = inputEl.dataset.thumbTarget;
        if (!targetId) return;
        const img = document.getElementById(targetId);
        if (!img) return;
        const placeholder = img.nextElementSibling;
        const url = inputEl.value.trim();
        if (!url) {
            img.style.display = 'none';
            img.removeAttribute('src');
            if (placeholder) placeholder.style.display = 'flex';
            return;
        }
        if (placeholder) placeholder.style.display = 'none';
        img.style.display = '';
        img.src = url;
    }

    function autoResizeDescriptionTextarea(el) {
        el.style.height = 'auto';
        el.style.height = Math.min(el.scrollHeight, 400) + 'px';
    }

    // Exposed so config_form.js can re-run the resize once the Objects tab
    // panel is actually visible (scrollHeight is unreliable while hidden).
    window.resizeAllObjectDescriptionTextareas = function() {
        document.querySelectorAll('.obj-description-textarea').forEach(autoResizeDescriptionTextarea);
    };

    // --- Object image lightbox ---
    let objectImageLightboxController = null;
    function openObjectImageLightbox(src) {
        const img = document.getElementById('object-image-lightbox-img');
        const unavailable = document.getElementById('object-image-lightbox-unavailable');
        if (img) {
            const showUnavailable = () => {
                img.style.display = 'none';
                if (unavailable) unavailable.hidden = false;
            };
            img.style.display = '';
            if (unavailable) unavailable.hidden = true;
            img.onerror = showUnavailable;
            if (!navigator.onLine && isExternalUrl(src)) {
                // Offline and the image lives on another server
                img.removeAttribute('src');
                showUnavailable();
            } else {
                img.src = src;
            }
        }
        if (!objectImageLightboxController) {
            objectImageLightboxController = new window.novaState.fn.ModalController('object-image-lightbox', {
                visibleClass: 'is-visible',
                closeOnBackdrop: true,
                closeOnEscape: true,
                skipFocus: true
            });
        }
        objectImageLightboxController.open();
    }

    document.addEventListener('change', function(e) {
        const actionBtn = e.target.closest('[data-action]');
        if (!actionBtn) return;
        const action = actionBtn.dataset.action;
        if (action === 'filter-objects' && typeof filterObjectsList === 'function') {
            filterObjectsList();
        }
    });

    function selectAllVisibleObjects() {
        const objectBlocks = document.querySelectorAll('.objects-list .object-grid-container');
        objectBlocks.forEach(block => {
            if (block.style.display !== 'none') {
                const cb = block.querySelector('.bulk-select-checkbox');
                if (cb) cb.checked = true;
            }
        });
        updateSelectionCount();
    }

    function deselectAllObjects() {
        document.querySelectorAll('.bulk-select-checkbox').forEach(cb => cb.checked = false);
        updateSelectionCount();
    }

    async function executeBulkAction(action) {
        const selectedCheckboxes = document.querySelectorAll('.bulk-select-checkbox:checked');
        const objectIds = Array.from(selectedCheckboxes).map(cb => cb.dataset.objectId);

        if (objectIds.length === 0) {
            await novaAlert(window.t('no_objects_selected'));
            return;
        }

        if (!(await novaConfirm(window.t('confirm_bulk_action', { action: action.toUpperCase(), count: objectIds.length })))) {
            return;
        }

        fetch('/api/bulk_update_objects', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ action: action, object_ids: objectIds })
        })
        .then(response => response.json())
        .then(async data => {
            if (data.status === 'success') {
                await novaAlert(data.message);
                window.location.reload(); // Reload to reflect state changes and re-run jinja logic
            } else {
                await novaAlert('Error: ' + data.message);
            }
        })
        .catch(async err => {
            console.error('Bulk action failed:', err);
            await novaAlert(window.t('bulk_action_failed'));
        });
    }

    // Summary, mismatch list and not-found list, translated via the shared
    // formatter in config_form.js; falls back to the server's message.
    function bulkFetchDetailsMessage(data) {
        if (typeof window.novaFetchDetailsReport !== 'function' || !data.summary) {
            return data.message;
        }
        const report = window.novaFetchDetailsReport(data);
        const parts = [report.summary.join('\n')];
        if (report.stopped) parts.push(window.t('fetch_simbad_stopped'));
        if (report.mismatches.length) {
            parts.push(window.t('fetch_mismatch_heading') + '\n' + report.mismatches.join('\n'));
        }
        if (report.notFound.length) {
            parts.push(window.t('not_found_in_simbad') + '\n' + report.notFound.join('\n'));
        }
        return parts.filter(Boolean).join('\n\n');
    }

    async function executeBulkFetchDetails() {
        const selectedCheckboxes = document.querySelectorAll('.bulk-select-checkbox:checked');
        const objectIds = Array.from(selectedCheckboxes).map(cb => cb.dataset.objectId);

        if (objectIds.length === 0) {
            await novaAlert(window.t('no_objects_selected'));
            return;
        }

        if (!(await novaConfirm(`Fetch missing details (type, magnitude, size, surface brightness, constellation) for ${objectIds.length} selected objects?\n\nThis may take a moment depending on the number of objects.`))) {
            return;
        }

        // Show a simple progress indicator
        const countDisplay = document.getElementById('object-count-display');
        const originalText = countDisplay ? countDisplay.textContent : '';
        if (countDisplay) {
            countDisplay.textContent = window.t('fetching_details_for', { count: objectIds.length });
            countDisplay.style.color = 'var(--accent-color)';
        }

        fetch('/api/bulk_fetch_details', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ object_ids: objectIds })
        })
        .then(response => response.json())
        .then(async data => {
            if (data.status === 'success') {
                await novaAlert(bulkFetchDetailsMessage(data));
                window.location.reload();
            } else {
                if (countDisplay) {
                    countDisplay.textContent = originalText;
                    countDisplay.style.color = '';
                }
                await novaAlert('Error: ' + data.message);
            }
        })
        .catch(async err => {
            console.error('Bulk fetch details failed:', err);
            if (countDisplay) {
                countDisplay.textContent = originalText;
                countDisplay.style.color = '';
            }
            await novaAlert(window.t('bulk_fetch_details_failed'));
        });
    }

    // --- Duplicate Checker Logic ---

    function openDuplicateChecker() {
        document.getElementById('duplicates-modal').classList.add('is-visible');
        document.getElementById('duplicates-list').innerHTML = '';
        document.getElementById('duplicates-loading').style.display = 'block';

        fetch('/api/find_duplicates')
        .then(r => r.json())
        .then(data => {
            document.getElementById('duplicates-loading').style.display = 'none';
            const list = document.getElementById('duplicates-list');

            if (data.duplicates.length === 0) {
                list.innerHTML = '<p style="text-align: center; padding: 20px;">' + window.t('no_potential_duplicates') + '</p>';
                return;
            }

            let html = '<table class="config-table"><thead><tr><th>Object A</th><th>Sep</th><th>Object B</th><th>Action</th></tr></thead><tbody>';

            data.duplicates.forEach((pair, idx) => {
                const rowId = `dup-row-${idx}`;
                const nameA = pair.object_a.Object;
                const nameB = pair.object_b.Object;

                html += `<tr id="${rowId}">
                    <td>
                        <strong>${nameA}</strong><br>
                        <small>${pair.object_a['Common Name'] || ''}</small><br>
                        <small class="muted-text">Src: ${pair.object_a.catalog_sources || 'Manual'}</small>
                    </td>
                    <td style="text-align: center; vertical-align: middle;">
                        ${pair.separation_arcmin}'
                    </td>
                    <td>
                        <strong>${nameB}</strong><br>
                        <small>${pair.object_b['Common Name'] || ''}</small><br>
                        <small class="muted-text">Src: ${pair.object_b.catalog_sources || 'Manual'}</small>
                    </td>
                    <td style="vertical-align: middle; text-align: center;">
                        <button class="action-button" style="font-size: 11px; margin-bottom: 5px;" data-action="merge-objects" data-keep-id="${nameA}" data-merge-id="${nameB}" data-row-id="${rowId}">${window.t('keep_a_merge_b')}</button><br>
                        <button class="action-button" style="font-size: 11px; margin-bottom: 5px;" data-action="merge-objects" data-keep-id="${nameB}" data-merge-id="${nameA}" data-row-id="${rowId}">${window.t('keep_b_merge_a')}</button><br>
                        <button class="action-button" style="font-size: 11px;" data-action="ignore-duplicate" data-name-a="${nameA}" data-name-b="${nameB}" data-row-id="${rowId}">${window.t('ignore_duplicate')}</button>
                    </td>
                </tr>`;
            });

            html += '</tbody></table>';
            list.innerHTML = html;
        })
        .catch(err => {
            console.error(err);
            document.getElementById('duplicates-loading').style.display = 'none';
            document.getElementById('duplicates-list').innerHTML = '<p style="color: ' + ((window.stylingUtils && window.stylingUtils.getDangerColor) ? window.stylingUtils.getDangerColor() : 'red') + '; text-align: center;">' + window.t('error_scanning_duplicates') + '</p>';
        });
    }

    async function mergeObjects(keepId, mergeId, rowId) {
        if (!(await novaConfirm(window.t('merge_confirm', { merge: mergeId, keep: keepId })))) {
            return;
        }

        fetch('/api/merge_objects', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ keep_id: keepId, merge_id: mergeId })
        })
        .then(r => r.json())
        .then(async data => {
            if (data.status === 'success') {
                const row = document.getElementById(rowId);
                if (row) row.remove();
                if (document.querySelectorAll('#duplicates-list tr').length <= 1) {
                    document.getElementById('duplicates-list').innerHTML = '<p style="text-align: center; padding: 20px;">' + window.t('all_duplicates_resolved') + '</p>';
                }
            } else {
                await novaAlert('Error: ' + data.message);
            }
        })
        .catch(async err => {
            await novaAlert('Merge failed: ' + err);
        });
    }

    function ignoreDuplicate(nameA, nameB, rowId) {
        fetch('/api/ignore_duplicate', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ name_a: nameA, name_b: nameB })
        })
        .then(r => r.json())
        .then(async data => {
            if (data.status === 'ok') {
                const row = document.getElementById(rowId);
                if (row) row.remove();
                if (document.querySelectorAll('#duplicates-list tr').length <= 1) {
                    document.getElementById('duplicates-list').innerHTML = '<p style="text-align: center; padding: 20px;">' + window.t('all_duplicates_resolved') + '</p>';
                }
            } else {
                await novaAlert('Error: ' + data.message);
            }
        })
        .catch(async err => {
            await novaAlert('Ignore failed: ' + err);
        });
    }

    function activateLazyTrix(container, inputId, placeholder) {
        // Prevent double initialization
        if (container.querySelector('trix-editor')) return;

        // Create the heavy editor element only now
        const editor = document.createElement('trix-editor');
        editor.setAttribute('input', inputId);
        editor.setAttribute('placeholder', placeholder);

        // Remove styling and interactivity from container to let Trix take over
        container.classList.remove('trix-lazy-box');
        container.removeAttribute('onclick');

        // Swap content
        container.innerHTML = '';
        container.appendChild(editor);

        // Optional: Focus the editor immediately
        // editor.focus();
    }

    // --- Clickable SIMBAD name suggestions under the Common Name input (#new_name) ---
    let simbadNameList = [];

    function getNameSuggestionsContainer() {
        let box = document.getElementById('new_name_suggestions');
        if (box) return box;
        const input = document.getElementById('new_name');
        if (!input) return null;
        box = document.createElement('div');
        box.id = 'new_name_suggestions';
        box.className = 'name-suggestions';
        box.hidden = true;
        input.insertAdjacentElement('afterend', box);
        return box;
    }

    function clearNameSuggestions() {
        simbadNameList = [];
        const box = document.getElementById('new_name_suggestions');
        if (box) {
            box.textContent = '';
            box.hidden = true;
        }
    }

    function renderNameSuggestions() {
        const box = getNameSuggestionsContainer();
        if (!box) return;
        const input = document.getElementById('new_name');
        const current = input ? input.value : '';
        const names = simbadNameList.filter(n => n && n !== current);
        box.textContent = '';
        if (!names.length) {
            box.hidden = true;
            return;
        }
        names.forEach((name, i) => {
            if (i > 0) {
                const sep = document.createElement('span');
                sep.className = 'name-suggestion-sep';
                sep.textContent = '·';
                box.appendChild(sep);
            }
            const btn = document.createElement('button');
            btn.type = 'button';
            btn.className = 'name-suggestion';
            btn.textContent = name;
            btn.addEventListener('click', () => {
                const target = document.getElementById('new_name');
                if (target) target.value = name;
                renderNameSuggestions();
            });
            box.appendChild(btn);
        });
        box.hidden = false;
    }

    // --- Search status box in the add form (#add_object_status) ---
    // Each Search click (and each form reset) bumps the sequence number, so
    // answers that arrive for an older search never touch the box or the form.
    let addSearchSeq = 0;

    const ADD_STATUS_ICONS = {
        loading: '<svg class="nova-toast-spinner" width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M8 2.5a5.5 5.5 0 1 1-5.5 5.5"/></svg>',
        info: '<svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M8 7.5v4.5M8 4.5v.01"/></svg>',
        error: '<svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M5 5l6 6M11 5l-6 6"/></svg>'
    };

    /**
     * Show the add-form status box.
     * @param {'loading'|'info'|'error'} state
     * @param {string|Node} main  — main line (text, or a node from buildSimbadSummary)
     * @param {string} [note]     — optional muted second line
     */
    function setAddObjectStatus(state, main, note) {
        const box = document.getElementById('add_object_status');
        if (!box) return;
        box.className = 'add-object-status add-object-status--' + state;
        box.textContent = '';

        const icon = document.createElement('span');
        icon.className = 'add-object-status-icon';
        icon.setAttribute('aria-hidden', 'true');
        icon.innerHTML = ADD_STATUS_ICONS[state] || ADD_STATUS_ICONS.info;

        const body = document.createElement('div');
        body.className = 'add-object-status-body';
        const mainEl = document.createElement('div');
        mainEl.className = 'add-object-status-main';
        if (main instanceof Node) mainEl.appendChild(main);
        else mainEl.textContent = main || '';
        body.appendChild(mainEl);
        if (note) {
            const noteEl = document.createElement('div');
            noteEl.className = 'add-object-status-note';
            noteEl.textContent = note;
            body.appendChild(noteEl);
        }

        box.appendChild(icon);
        box.appendChild(body);
        box.hidden = false;
    }

    function clearAddObjectStatus() {
        const box = document.getElementById('add_object_status');
        if (!box) return;
        box.textContent = '';
        box.className = 'add-object-status';
        box.hidden = true;
    }

    function hasStatusValue(value) {
        if (value === null || value === undefined) return false;
        const text = String(value).trim();
        return text !== '' && !['N/A', 'None', 'null', 'undefined', '--'].includes(text);
    }

    /**
     * "SIMBAD IDENTIFIED: M 31 · Galaxy · Andromeda": micro-label, then the
     * SIMBAD main ID (mono) · readable object type · constellation name.
     * Empty parts are left out; with none left, the fallback text follows the label.
     */
    function buildSimbadSummary(mainId, objectType, constellation, fallback) {
        const parts = [];
        if (hasStatusValue(mainId)) parts.push({ text: String(mainId).trim(), isId: true });
        if (hasStatusValue(objectType)) parts.push({ text: String(objectType).trim() });
        if (hasStatusValue(constellation)) parts.push({ text: String(constellation).trim() });
        if (!parts.length) parts.push({ text: String(fallback || '').trim() });
        const frag = document.createDocumentFragment();
        const label = document.createElement('span');
        label.className = 'add-object-status-label';
        label.textContent = window.t('simbad_identified');
        frag.appendChild(label);
        parts.forEach((part, i) => {
            if (i > 0) {
                const sep = document.createElement('span');
                sep.className = 'add-object-status-sep';
                sep.textContent = '·';
                frag.appendChild(sep);
            }
            const span = document.createElement('span');
            if (part.isId) span.className = 'add-object-status-id';
            span.textContent = part.text;
            frag.appendChild(span);
        });
        return frag;
    }

    function resetAddObjectForm() {
        const fieldsToClear = [
            'new_object', 'new_name', 'new_ra', 'new_dec', 'new_constellation',
            'new_type', 'new_magnitude', 'new_size', 'new_sb',
            'new_project_hidden', 'new_shared_notes_hidden',
            'new_image_url', 'new_image_credit', 'new_image_source_link',
            'new_description_text', 'new_description_credit', 'new_description_source_link'
        ];

        fieldsToClear.forEach(id => {
            const el = document.getElementById(id);
            if (el) {
                el.value = '';
                el.readOnly = false; // Ensure all are unlocked
            }
        });

        clearNameSuggestions();

        // --- NEW: Reset new_is_active checkbox ---
        const newIsActive = document.getElementById('new_is_active');
        if (newIsActive) newIsActive.checked = true; // Default to checked
        // --- END NEW ---

        const newProjectEditor = document.getElementById('new_project_editor');
        if (newProjectEditor) newProjectEditor.editor.loadHTML('');

        const newSharedNotesEditor = document.getElementById('new_shared_notes_editor');
        if (newSharedNotesEditor) newSharedNotesEditor.editor.loadHTML('');

        const newIsShared = document.getElementById('new_is_shared');
        if (newIsShared) newIsShared.checked = false;

        document.getElementById('object_result').innerHTML = '';
        addSearchSeq++; // late answers from the cancelled search are ignored
        clearAddObjectStatus();

        document.getElementById('submit_new_object').style.display = 'inline-block';
        document.getElementById('confirm_add_object').style.display = 'none';
        document.getElementById('edit_object').style.display = 'none';
        document.getElementById('cancel_add_object').style.display = 'none';
    }

    // --- Event Listeners (run once the DOM is loaded) ---
    // We wrap this in a check in case the script is loaded multiple times
    if (!window.objectScriptLoaded) {
        window.objectScriptLoaded = true;

        document.addEventListener('DOMContentLoaded', () => {
            window.resizeAllObjectDescriptionTextareas();
            initCatalogImportConfirmations();
            // Attach event listeners to tab buttons
            const tabButtons = document.querySelectorAll('#objects-tab-content .detail-tab-button[data-tab]');
            tabButtons.forEach(button => {
                button.addEventListener('click', function(e) {
                    // Don't trigger if clicking on help badge
                    if (e.target.classList.contains('help-badge')) {
                        return;
                    }
                    const tabName = this.getAttribute('data-tab');
                    if (tabName) {
                        showObjectSubTab(tabName);
                    }
                });
            });

            // Restore last active sub-tab
            const lastSubTab = localStorage.getItem('activeObjectSubTab');
            if (lastSubTab) {
                // Use requestAnimationFrame to ensure the function exists
                // when this script (inside an include) is parsed.
                requestAnimationFrame(() => {
                    // Check if function exists before calling
                    if (typeof showObjectSubTab === 'function') {
                        showObjectSubTab(lastSubTab);
                    } else {
                        console.warn('showObjectSubTab not defined yet, defaulting to first tab.');
                    }
                });
            }

            // Pre-fill "Add New Object" form from URL params (Scan Frame → Add to DB)
            const _urlP = new URLSearchParams(window.location.search);
            const _pfId = _urlP.get('prefill_id');
            if (_pfId) {
                requestAnimationFrame(() => {
                    showObjectSubTab('add');
                    const _f = (id, val) => {
                        const el = document.getElementById(id);
                         if (el && val) el.value = val;
                    };
                    _f('new_object', _pfId);
                    _f('new_ra',     _urlP.get('prefill_ra'));
                    _f('new_dec',    _urlP.get('prefill_dec'));
                    _f('new_type',   _urlP.get('prefill_type'));
                    _f('new_size',   _urlP.get('prefill_size'));
                });
            }

            // --- Add Object Form Logic ---
            const resultDiv = document.getElementById('object_result');
            const submitNewObjectBtn = document.getElementById('submit_new_object');
            const confirmAddObjectBtn = document.getElementById('confirm_add_object');
            const editObjectBtn = document.getElementById('edit_object');
            const cancelAddObjectBtn = document.getElementById('cancel_add_object');

            // Clickable name suggestions under #new_name (created once)
            getNameSuggestionsContainer();

            if (submitNewObjectBtn) {
                submitNewObjectBtn.addEventListener('click', async e => {
                    e.preventDefault();
                    clearNameSuggestions();
                    const objectNameInput = document.getElementById('new_object');
                    const objectName = objectNameInput.value.trim();
                    if (!objectName) {
                        await novaAlert("Please enter an object identifier.");
                        return;
                    }

                    // 1. Normalize the name, just as you requested
                    const normName = normalizeObjectNameJS(objectName);
                    const searchSeq = ++addSearchSeq;
                    const isCurrentSearch = () => searchSeq === addSearchSeq;
                    resultDiv.innerHTML = ''; // #object_result now only holds Confirm/save errors
                    setAddObjectStatus('loading', window.t('checking_library'));

                    // --- 2. NEW LOGIC: PATH A (Check Local DB First) ---
                    // It calls the /api/get_object_data/ endpoint with the *normalized* name
                    fetch(`/api/get_object_data/${normName}`)
                    .then(response => {
                        if (response.ok) {
                            return response.json(); // Object was found locally
                        }
                        // Object not found, throw an error to trigger Path B (SIMBAD)
                        throw new Error('Object not found in local library. Checking SIMBAD...');
                    })
                    .then(data => {
                        // --- PATH A: SUCCESS - Object Found Locally ---
                        if (!isCurrentSearch()) return;
                        setAddObjectStatus('info', window.t('object_found_in_library'));

                        // Populate form with YOUR LOCAL data
                        objectNameInput.value = data.Object; // Use the canonical name
                        document.getElementById('new_name').value = data["Common Name"];
                        document.getElementById('new_ra').value = data["RA (hours)"];
                        document.getElementById('new_dec').value = data["DEC (degrees)"];
                        document.getElementById('new_constellation').value = data.Constellation || '';
                        document.getElementById('new_type').value = data.Type || '';
                        document.getElementById('new_magnitude').value = data.Magnitude || '';
                        document.getElementById('new_size').value = data.Size || '';
                        document.getElementById('new_sb').value = data.SB || '';

                        // --- NEW: Populate Active Project state ---
                        const isActive = data.ActiveProject || false;
                        document.getElementById('new_is_active').checked = isActive;
                        // --- END NEW ---

                        // Populate Trix editors with local notes
                        const projectEditor = document.getElementById('new_project_editor');
                        if (projectEditor) projectEditor.editor.loadHTML(data.Project || '');

                        // Multi-user mode fields (will be ignored if elements don't exist)
                        const sharedNotesEditor = document.getElementById('new_shared_notes_editor');
                        if (sharedNotesEditor) sharedNotesEditor.editor.loadHTML(data.shared_notes || '');

                        const isSharedCheck = document.getElementById('new_is_shared');
                        if (isSharedCheck) {
                            isSharedCheck.checked = data.is_shared || false;
                            isSharedCheck.disabled = !!data.original_user_id; // Disable if imported
                        }

                        // Set form state to "Edit" (not "Confirm Add")
                        ['new_object', 'new_name', 'new_ra', 'new_dec'].forEach(id => document.getElementById(id).readOnly = true);
                        ['confirm_add_object', 'edit_object', 'cancel_add_object'].forEach(id => {
                            if (document.getElementById(id)) document.getElementById(id).style.display = 'inline-block';
                        });
                        submitNewObjectBtn.style.display = 'none';

                    })
                    .catch(err => {
                        // --- 3. PATH B: FAILED - Object Not Local, Search SIMBAD ---
                        // This is the ORIGINAL search logic, running only if the local check fails
                        if (!isCurrentSearch()) return;
                        setAddObjectStatus('loading', window.t('searching_simbad_for', { id: objectName }));

                        fetch("/search_object", { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ object: objectName })})
                        .then(r => r.json()).then(data => {
                          if (!isCurrentSearch()) return;
                          if (data && data.code === "already_in_library") {
                            const alreadyErr = new Error(data.message);
                            alreadyErr.alreadyInLibrary = true;
                            throw alreadyErr;
                          }
                          if (data.status !== "success") {
                            const _simbadErr = new Error(data.message);
                            _simbadErr.code = data.code;
                            throw _simbadErr;
                          }

                          // Populate with SIMBAD data
                          document.getElementById('new_name').value = data.data["Common Name"];
                          document.getElementById('new_ra').value = data.data["RA (hours)"];
                          document.getElementById('new_dec').value = data.data["DEC (degrees)"];
                          document.getElementById('new_constellation').value = data.data["Constellation"] || '';
                          ['new_name', 'new_ra', 'new_dec'].forEach(id => document.getElementById(id).readOnly = true);
                          simbadNameList = Array.isArray(data.data["SIMBAD Names"]) ? data.data["SIMBAD Names"] : [];
                          renderNameSuggestions();

                          // --- NEW: Set Active Project state for SIMBAD data (default true) ---
                          document.getElementById('new_is_active').checked = true;
                          // --- END NEW ---

                          // What SIMBAD identified; the details fetch below asks about this same object
                          const simbadMainId = data.data["SIMBAD Main ID"] || '';
                          // Readable type / full constellation name for the box; raw code / abbreviation as fallback
                          const simbadObjectType = data.data["SIMBAD Object Type Label"] || data.data["SIMBAD Object Type"] || '';
                          const simbadConstellation = data.data["Constellation Name"] || data.data["Constellation"] || '';
                          const showSimbadResult = (note) => {
                            const summary = buildSimbadSummary(simbadMainId, simbadObjectType, simbadConstellation, objectName);
                            setAddObjectStatus('info', summary, note);
                          };
                          setAddObjectStatus('loading', window.t('loading_details'));

                          // Set form state to "Confirm Add" right away; details load in the background
                          ['confirm_add_object', 'edit_object', 'cancel_add_object'].forEach(id => {
                              if (document.getElementById(id)) document.getElementById(id).style.display = 'inline-block';
                          });
                          submitNewObjectBtn.style.display = 'none';

                          // Non-blocking details fetch with a 20s timeout. Its own chain, so
                          // failures here never reach PATH C below.
                          const isStale = () => !isCurrentSearch() || document.getElementById('new_object').value.trim() !== objectName;
                          const detailsController = new AbortController();
                          const detailsTimeout = setTimeout(() => detailsController.abort(), 20000);
                          const detailsBody = { object: objectName };
                          if (simbadMainId) detailsBody.simbad_id = simbadMainId;
                          fetch("/fetch_object_details", { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(detailsBody), signal: detailsController.signal })
                          .then(r => r.json()).then(extra => {
                            if (isStale()) return;
                            if (extra.code === 'simbad_unavailable') {
                              const _detailsErr = new Error(extra.message || 'SIMBAD unavailable');
                              _detailsErr.code = 'simbad_unavailable';
                              throw _detailsErr;
                            }
                            if (extra.status !== 'success') throw new Error(extra.message || 'Details unavailable');
                            document.getElementById('new_type').value = extra.data.Type || '';
                            document.getElementById('new_magnitude').value = extra.data.Magnitude || '';
                            document.getElementById('new_size').value = extra.data.Size || '';
                            document.getElementById('new_sb').value = extra.data.SB || '';
                            showSimbadResult();
                          })
                          .catch(detailsErr => {
                            if (isStale()) return;
                            // Timeout or details error: keep coordinates and buttons, allow manual entry
                            ['new_type', 'new_magnitude', 'new_size', 'new_sb'].forEach(id => {
                                const el = document.getElementById(id);
                                if (el) el.readOnly = false;
                            });
                            if (detailsErr && detailsErr.code === 'simbad_unavailable') {
                              showSimbadResult(window.t('simbad_not_reachable'));
                            } else {
                              showSimbadResult(window.t('details_unavailable_manual'));
                            }
                          })
                          .finally(() => clearTimeout(detailsTimeout));
                        })
                        .catch(simbadErr => {
                          if (!isCurrentSearch()) return;
                          if (simbadErr && simbadErr.alreadyInLibrary) {
                            // Already in the library: show only the server message (translated
                            // server-side) and leave the form exactly as it was before the search.
                            setAddObjectStatus('error', simbadErr.message);
                            return;
                          }
                          // --- 4. PATH C: BOTH LOCAL AND SIMBAD FAILED ---
                          let searchErrorKey = 'simbad_error';
                          if (simbadErr && simbadErr.code === 'simbad_unavailable') searchErrorKey = 'simbad_not_reachable';
                          else if (simbadErr && simbadErr.code === 'not_found') searchErrorKey = 'not_found_in_simbad';
                          setAddObjectStatus('error', window.t(searchErrorKey), window.t('add_object_manually_hint'));
                          ['confirm_add_object', 'edit_object', 'cancel_add_object'].forEach(id => {
                              if (document.getElementById(id)) document.getElementById(id).style.display = 'inline-block';
                          });
                          submitNewObjectBtn.style.display = 'none';
                          // Unlock all fields for manual entry
                          ['new_name', 'new_ra', 'new_dec', 'new_constellation', 'new_type', 'new_magnitude', 'new_size', 'new_sb', 'new_project_hidden', 'new_object', 'new_shared_notes_hidden', 'new_is_shared', 'new_is_active'].forEach(id => {
                              const el = document.getElementById(id);
                              if(el) el.readOnly = false;
                          });
                        });
                    });
                });
            }
            if (confirmAddObjectBtn) {
                confirmAddObjectBtn.addEventListener('click', async e => {
                    e.preventDefault();
                    const raInput = document.getElementById('new_ra').value;
                    const decInput = document.getElementById('new_dec').value;

                    let raDecimal = parseRAToDecimal(raInput);
                    const decDecimal = parseDecToDecimal(decInput);

                    // --- FORMAT CHECK: Detect Degrees vs Hours ---
                    if (raDecimal > 24.0) {
                        const correctedRA = raDecimal / 15.0;
                        const userConfirmed = await novaConfirm(
                            `Warning: RA value (${raDecimal.toFixed(2)}) is > 24, which implies Degrees.\n\n` +
                            `Do you want to automatically convert this to ${correctedRA.toFixed(4)} Hours?`
                        );

                        if (userConfirmed) {
                            raDecimal = correctedRA;
                            // Optional: Update the UI to reflect the fix
                            document.getElementById('new_ra').value = raDecimal.toFixed(5);
                        } else {
                            return; // Stop submission so user can fix manually
                        }
                    }
                    // ---------------------------------------------

                    const payload = {
                        object: document.getElementById('new_object').value,
                        name: document.getElementById('new_name').value,
                        ra: raDecimal,
                        dec: decDecimal,
                        project: document.getElementById('new_project_hidden').value,
                        type: document.getElementById('new_type').value,
                        magnitude: document.getElementById('new_magnitude').value,
                        size: document.getElementById('new_size').value,
                        constellation: document.getElementById('new_constellation').value,
                        sb: document.getElementById('new_sb').value,
                        shared_notes: document.getElementById('new_shared_notes_hidden') ? document.getElementById('new_shared_notes_hidden').value : '',
                        is_shared: document.getElementById('new_is_shared') ? document.getElementById('new_is_shared').checked : false,
                        // --- NEW: Include Active Project Status ---
                        is_active: document.getElementById('new_is_active') ? document.getElementById('new_is_active').checked : false,
                        // --- END NEW ---
                        // --- NEW: Inspiration Fields ---
                        image_url: document.getElementById('new_image_url').value,
                        image_credit: document.getElementById('new_image_credit').value,
                        image_source_link: document.getElementById('new_image_source_link').value,
                        description_text: document.getElementById('new_description_text').value,
                        description_credit: document.getElementById('new_description_credit').value,
                        description_source_link: document.getElementById('new_description_source_link').value
                    };

                    fetch("/confirm_object", { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) })
                    .then(r => r.json()).then(data => {
                        if (data.status === "success") { window.location.reload(); }
                        else { throw new Error(data.message); }
                    }).catch(err => { resultDiv.innerHTML = `<p class="error">Error: ${window.escapeHtml(err.message)}</p>`; });
                });
            }
            if (editObjectBtn) {
                editObjectBtn.addEventListener('click', e => {
                    e.preventDefault();
                    ['new_name', 'new_ra', 'new_dec', 'new_type', 'new_magnitude', 'new_size', 'new_sb', 'new_project_hidden', 'new_object', 'new_shared_notes_hidden', 'new_is_shared', 'new_is_active'].forEach(id => {
                        const el = document.getElementById(id);
                        if(el) el.readOnly = false;
                    });
                });
            }
            if (cancelAddObjectBtn) {
                cancelAddObjectBtn.addEventListener('click', e => {
                    e.preventDefault();
                    resetAddObjectForm();
                });
            }

            // (Old 'update-single-object-btn' listener removed; using 'saveObjectData' from config_form.html)

            // --- Wire up import conflicts modal close button ---
            var closeBtn = document.getElementById('import-conflicts-modal-close-btn');
            if (closeBtn) {
                closeBtn.addEventListener('click', function(e) {
                    e.preventDefault();
                    if (importConflictsController) importConflictsController.close();
                });
            }

            // --- Check for open_conflicts=1 on page load ---
            var params = new URLSearchParams(window.location.search);
            if (params.get('open_conflicts') === '1') {
                fetchAndRenderImportConflicts();
            }

            // Update the button on page load
            updateImportConflictsTabButton();
        });
    }

    // --- Import Conflicts Modal Functions ---

    /**
     * Fetch current conflict count and update the header tab button
     * (text, visibility) to match the real remaining count.
     */
    function updateImportConflictsTabButton() {
        fetch('/api/import_conflicts')
            .then(function(r) { return r.json(); })
            .then(function(data) {
                var btn = document.getElementById('review-import-conflicts-tab-btn');
                if (!btn) return;
                if (data && data.pending && Array.isArray(data.conflicts) && data.conflicts.length > 0) {
                    var names = new Set();
                    data.conflicts.forEach(function(c) { if (c.object_name) names.add(c.object_name); });
                    btn.textContent = window.t(names.size === 1 ? 'review_import_differences_count_one' : 'review_import_differences_count_other', { count: names.size });
                    btn.style.display = '';
                } else {
                    btn.textContent = window.t('review_import_differences');
                    btn.style.display = 'none';
                }
            })
            .catch(function(err) { console.error('[objects_section] Import conflicts check failed:', err); });
    }

    let importConflictsController = null;

    function _renderCatalogValue(val) {
        if (val === null || val === undefined) return '';
        if (typeof val === 'object') {
            // Synthetic curation-trio field: show the primary sub-field value.
            return val.image_url || val.description_text || '';
        }
        return String(val);
    }

    /**
     * Truncate a string for safe display in narrow table cells.
     * Returns the first maxLen characters + '…' if exceeded, otherwise as-is.
     */
    function _truncateForDisplay(str, maxLen) {
        maxLen = maxLen || 100;
        if (!str) return '';
        var s = String(str);
        if (s.length <= maxLen) return s;
        return s.substring(0, maxLen) + '…';
    }

    /**
     * Escape a string for safe embedding inside an HTML attribute value.
     */
    function _escapeHtmlAttr(str) {
        if (!str) return '';
        return String(str).replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
    }

    function fetchAndRenderImportConflicts() {
        // Cache the controller instance — reuse across calls (matches base.js pattern)
        if (!importConflictsController) {
            importConflictsController = new window.novaState.fn.ModalController('import-conflicts-modal', {
                contentId: null,
                visibleClass: 'is-visible',
                closeOnBackdrop: true,
                closeOnEscape: true,
                skipFocus: true
            });
        }

        importConflictsController.open();

        var list = document.getElementById('import-conflicts-list');
        var loading = document.getElementById('import-conflicts-loading');

        list.innerHTML = '';
        if (loading) loading.style.display = 'block';

        fetch('/api/import_conflicts')
            .then(function(r) { return r.json(); })
            .then(function(data) {
                if (loading) loading.style.display = 'none';

                if (!data.pending || !Array.isArray(data.conflicts) || data.conflicts.length === 0) {
                    list.innerHTML = '<p style="text-align: center; padding: 20px;">' + window.t('no_import_conflicts') + '</p>';
                    return;
                }

                // Group by object_name
                var grouped = {};
                data.conflicts.forEach(function(entry) {
                    (grouped[entry.object_name] = grouped[entry.object_name] || []).push(entry);
                });

                var packName = data.pack_name;
                var html = '<table class="conflict-table"><colgroup><col><col><col><col><col></colgroup><thead><tr>';
                html += '<th>' + window.t('object_name') + '</th>';
                html += '<th>' + window.t('field') + '</th>';
                html += '<th>' + window.t('your_value') + '</th>';
                html += '<th>' + window.t('catalog_value') + '</th>';
                html += '<th>' + window.t('action') + '</th>';
                html += '</tr></thead><tbody>';

                Object.keys(grouped).forEach(function(objectName) {
                    grouped[objectName].forEach(function(entry) {
                        html += '<tr data-object-name="' + objectName + '">';
                        html += '<td>' + objectName + '</td>';
                        html += '<td data-cell="field">' + entry.field + '</td>';
                        html += '<td data-cell="your_value" title="' + _escapeHtmlAttr(entry.existing_value !== null && entry.existing_value !== undefined ? String(entry.existing_value) : '') + '">' + _truncateForDisplay(entry.existing_value) + '</td>';
                        html += '<td data-cell="catalog_value" title="' + _escapeHtmlAttr(_renderCatalogValue(entry.catalog_value)) + '">' + _truncateForDisplay(_renderCatalogValue(entry.catalog_value)) + '</td>';
                        html += '<td style="white-space: nowrap;">';
                        html += '<button class="action-button" style="font-size: 10px; margin-right: 4px;" data-action="keep-conflict" data-object-name="' + objectName + '">' + window.t('keep_mine') + '</button> ';
                        html += '<button class="action-button" style="font-size: 10px;" data-action="take-catalog" data-object-name="' + objectName + '">' + window.t('take_catalog') + '</button>';
                        html += '</td></tr>';
                    });
                });

                html += '</tbody></table>';
                if (packName) {
                    html = '<p style="font-size: 13px; color: var(--text-secondary); margin-bottom: 10px;">' + window.t('conflicts_from_pack', { pack: packName }) + '</p>' + html;
                }
                list.innerHTML = html;
            })
            .catch(function(err) {
                if (loading) loading.style.display = 'none';
                console.error('[objects_section] Failed to fetch import conflicts:', err);
                list.innerHTML = '<p style="color: ' + ((window.stylingUtils && window.stylingUtils.getDangerColor) ? window.stylingUtils.getDangerColor() : 'red') + '; text-align: center;">' + window.t('error_fetching_conflicts') + '</p>';
            });
    }

    async function submitImportConflictDecision(objectName, decision) {
        fetch('/api/resolve_import_conflicts', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ decisions: { [objectName]: decision } })
        })
            .then(function(r) { return r.json(); })
            .then(async function(data) {
                if (data.error) {
                    await novaAlert('Error: ' + data.error);
                    return;
                }

                // Remove all rows for this object (one row per field)
                var rows = document.querySelectorAll('#import-conflicts-list tr[data-object-name="' + objectName + '"]');
                rows.forEach(function(row) { row.remove(); });

                // If no data rows left, show "all resolved"
                var remaining = document.querySelectorAll('#import-conflicts-list tbody tr');
                if (remaining.length === 0) {
                    document.getElementById('import-conflicts-list').innerHTML = '<p style="text-align: center; padding: 20px;">' + window.t('all_import_conflicts_resolved') + '</p>';
                }

                // Re-sync the header button with the real remaining count
                updateImportConflictsTabButton();
            })
            .catch(async function(err) {
                await novaAlert(window.t('error_submitting_decision'));
                console.error('[objects_section] Failed to submit decision:', err);
            });
    }

    // --- Event delegation for conflict action buttons ---
    document.addEventListener('click', function(e) {
        var btn = e.target.closest('[data-action="keep-conflict"]');
        if (btn) {
            e.preventDefault();
            submitImportConflictDecision(btn.dataset.objectName, 'keep');
            return;
        }
        var takeBtn = e.target.closest('[data-action="take-catalog"]');
        if (takeBtn) {
            e.preventDefault();
            submitImportConflictDecision(takeBtn.dataset.objectName, 'catalog');
        }
    });

    function initCatalogImportConfirmations() {
        document.querySelectorAll('form.catalog-import-form').forEach(function(form) {
            const packName = form.getAttribute('data-pack-name') || 'Catalog';
            form.dataset.confirm = window.t('confirm_catalog_import', { name: packName });
        });
    }

    // Expose functions needed by HTML inline event handlers
    window.filterObjectsList = filterObjectsList;
    window.selectAllVisibleObjects = selectAllVisibleObjects;
    window.deselectAllObjects = deselectAllObjects;
    window.executeBulkAction = executeBulkAction;
    window.openDuplicateChecker = openDuplicateChecker;
    window.mergeObjects = mergeObjects;
    window.activateLazyTrix = activateLazyTrix;
    window.fetchAndRenderImportConflicts = fetchAndRenderImportConflicts;
    window.submitImportConflictDecision = submitImportConflictDecision;
})();
