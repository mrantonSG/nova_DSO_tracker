(function() {
    'use strict';

    // Guard against double initialization
    if (window.journalSectionInitialized) return;
    window.journalSectionInitialized = true;

    // --- Public API (Minimal Window Exposure) ---
    // ONLY expose functions called from Jinja-generated URLs
    window.loadSessionViaAjax = loadSessionViaAjax;

    // --- State ---
    let currentRigData = null;

    // --- TOP-LEVEL PRINT: fetches the same report HTML the preview iframe
    // loads (via iframe.dataset.src / the show_journal_report_page /
    // show_project_report_page URLs), extracts its .a4-page content, and
    // injects it into #print-report-container (see templates/base.html and
    // static/css/print-report.css) so window.print() can print it directly
    // instead of going through the iframe.
    //
    // reportType must be 'journal' or 'project' — it selects the scoped
    // print CSS (.report-journal / .report-project) that avoids class-name
    // collisions between the two report layouts.
    async function printReportViaTopLevel(reportUrl, reportType) {
        if (!reportUrl) {
            console.error('[JOURNAL_SECTION] printReportViaTopLevel: no reportUrl provided');
            return;
        }

        const container = document.getElementById('print-report-container');
        if (!container) {
            console.error('[JOURNAL_SECTION] printReportViaTopLevel: #print-report-container not found in DOM');
            return;
        }

        let htmlContent;
        try {
            const response = await fetch(reportUrl);
            if (!response.ok) {
                console.error('[JOURNAL_SECTION] printReportViaTopLevel: failed to fetch report (' + response.status + '): ' + reportUrl);
                return;
            }
            htmlContent = await response.text();
        } catch (e) {
            console.error('[JOURNAL_SECTION] printReportViaTopLevel: failed to fetch report: ' + reportUrl, e);
            return;
        }

        // The report templates (journal_report.html / project_report.html) are
        // full standalone documents; the printable content is the .a4-page
        // div they render inside <body>.
        const parser = new DOMParser();
        const reportDoc = parser.parseFromString(htmlContent, 'text/html');
        const reportContent = reportDoc.querySelector('.a4-page');

        if (!reportContent) {
            console.error('[JOURNAL_SECTION] printReportViaTopLevel: could not find .a4-page content in fetched report: ' + reportUrl);
            return;
        }

        container.className = 'print-only report-' + reportType;
        container.innerHTML = reportContent.outerHTML;

        window.print();
    }

    // Drives the "Download PDF" button (data-action="download-report").
    // reportType is derived from which report tab the button belongs to —
    // the journal-session report tab uses iframe id 'report-preview-frame',
    // the project report tab uses 'project-report-frame'.
    async function printVisibleReport(buttonElement, iframeId) {
        const iframe = document.getElementById(iframeId);
        const reportUrl = iframe ? (iframe.dataset.src || iframe.src) : null;
        if (!iframe || !reportUrl) {
            await novaAlert(window.t('report_frame_not_found'));
            return;
        }

        const reportType = iframeId === 'project-report-frame' ? 'project' : 'journal';

        const buttonOriginalText = buttonElement.textContent;
        buttonElement.textContent = window.t('preparing_print_view');
        buttonElement.disabled = true;

        try {
            await printReportViaTopLevel(reportUrl, reportType);
        } catch (err) {
            console.error(err);
            await novaAlert("Error preparing print view: " + err.message);
        } finally {
            buttonElement.textContent = buttonOriginalText;
            buttonElement.disabled = false;
        }
    }

    function showDetailTab(tabName) {
        const wrapper = document.getElementById('session-detail-wrapper');
        const isEditingOrAdding = wrapper.classList.contains('is-editing') || wrapper.classList.contains('is-adding');
        const modeSelector = isEditingOrAdding ? '.edit-mode-form' : '.view-mode';

        document.querySelectorAll(`${modeSelector} .detail-tab-content`).forEach(tab => tab.classList.remove('active'));
        document.querySelectorAll('.detail-tab-button').forEach(button => button.classList.remove('active'));

        const selectedTabContent = document.querySelector(`${modeSelector} #${tabName}-tab`);
        if (selectedTabContent) selectedTabContent.classList.add('active');

        const selectedTabButton = document.querySelector(`.detail-tab-button[data-tab="${tabName}"]`);
        if (selectedTabButton && !isEditingOrAdding) selectedTabButton.classList.add('active');

        // --- NEW: Lazy load the report preview if selecting the report tab ---
        if (tabName === 'report') {
            const iframe = document.getElementById('report-preview-frame');
            if (iframe && !iframe.src && iframe.dataset.src) {
                iframe.src = iframe.dataset.src; // Load the URL only when tab is clicked
            }
        }
    }

    // Section tabs of the session edit/add form (panels stay inside the one form)
    function showFormTab(tabName) {
        const form = document.getElementById('journal-detail-form');
        if (!form) return;
        form.querySelectorAll('.form-tab-panel').forEach(panel => {
            panel.classList.toggle('form-tab-panel--hidden', panel.dataset.formPanel !== tabName);
        });
        form.querySelectorAll('.form-tab-button').forEach(button => {
            const isActive = button.dataset.formTab === tabName;
            button.classList.toggle('is-active', isActive);
            button.setAttribute('aria-selected', isActive ? 'true' : 'false');
        });
    }

    function attachFormTabListeners() {
        // Delegated: the form lives inside .session-detail-column, which loadSessionViaAjax replaces
        document.addEventListener('click', function(e) {
            const tabBtn = e.target.closest('#journal-detail-form .form-tab-button');
            if (!tabBtn) return;
            e.preventDefault();
            showFormTab(tabBtn.dataset.formTab);
        });

        // 'invalid' does not bubble, so listen in the capture phase. Switch only
        // for the first invalid field of a validation pass (the one the browser focuses).
        let switchedThisPass = false;
        document.addEventListener('invalid', function(e) {
            if (switchedThisPass) return;
            const panel = e.target.closest && e.target.closest('#journal-detail-form .form-tab-panel');
            if (!panel) return;
            switchedThisPass = true;
            setTimeout(() => { switchedThisPass = false; }, 0);
            showFormTab(panel.dataset.formPanel);
        }, true);
    }

    function populateEditForm(data) {
        if (!data) return;
        const form = document.getElementById('journal-detail-form');

        // Fix: Explicitly set the location select value
        if (data.location_name) {
            form.elements['location_name'].value = data.location_name;
        }

        form.elements['seeing_observed_fwhm'].value = data.seeing_observed_fwhm || '';
        form.elements['sky_sqm_observed'].value = data.sky_sqm_observed || '';
        form.elements['moon_illumination_session'].value = data.moon_illumination_session || '';
        form.elements['moon_angular_separation_session'].value = data.moon_angular_separation_session || '';

        // The record_uid alone decides which rig the session names; no fallback
        // to the row number or to the rig name.
        const rigUid = data.rig_record_uid;
        let rigId = '';
        if (rigUid && window.availableRigs) {
            const matchingRig = window.availableRigs.find(rig => rig.rig_uid === rigUid);
            if (matchingRig) rigId = matchingRig.rig_id;
        }

        const rigSelector = document.getElementById('rig-selector-edit');
        if (rigSelector) {
            rigSelector.value = rigId || '';
        } else {
            console.error('[populateEditForm] Rig selector element not found!');
        }
        form.elements['telescope_setup_notes'].value = data.telescope_setup_notes || '';
        form.elements['guiding_rms_avg_arcsec'].value = data.guiding_rms_avg_arcsec || '';
        form.elements['exposure_time_per_sub_sec'].value = data.exposure_time_per_sub_sec || '';
        form.elements['number_of_subs_light'].value = data.number_of_subs_light || '';
        form.elements['filter_used_session'].value = data.filter_used_session || '';
        form.elements['gain_setting'].value = data.gain_setting || '';
        form.elements['offset_setting'].value = data.offset_setting || '';
        // Radio group: setting .value to '' matches no radio, so clear explicitly first
        form.querySelectorAll('input[name="session_rating_subjective"]').forEach(r => { r.checked = false; });
        form.elements['session_rating_subjective'].value = data.session_rating_subjective || '';
        const journalEditor = document.getElementById('journal-notes-editor');
        if (journalEditor && journalEditor.editor) {
            journalEditor.editor.loadHTML(data.notes || '');
        } else {
            document.getElementById('journal-notes-hidden').value = data.notes || '';
        }
        form.elements['transparency_observed_scale'].value = data.transparency_observed_scale || '';
        form.elements['weather_notes'].value = data.weather_notes || '';
        form.elements['guiding_equipment'].value = data.guiding_equipment || '';
        // Structured dither fields
        form.elements['dither_pixels'].value = data.dither_pixels || '';
        form.elements['dither_every_n'].value = data.dither_every_n || '';
        // Notes field — use dither_notes if set, otherwise fall back to legacy dither_details
        form.elements['dither_notes'].value = data.dither_notes || data.dither_details || '';
        form.elements['acquisition_software'].value = data.acquisition_software || '';
        form.elements['camera_temp_setpoint_c'].value = data.camera_temp_setpoint_c !== null ? data.camera_temp_setpoint_c : '';
        form.elements['camera_temp_actual_avg_c'].value = data.camera_temp_actual_avg_c !== null ? data.camera_temp_actual_avg_c : '';
        form.elements['binning_session'].value = data.binning_session || '';
        form.elements['darks_strategy'].value = data.darks_strategy || '';
        form.elements['flats_strategy'].value = data.flats_strategy || '';
        form.elements['bias_darkflats_strategy'].value = data.bias_darkflats_strategy || '';
        const monoFilters = ['L', 'R', 'G', 'B', 'Ha', 'OIII', 'SII'];
         monoFilters.forEach(filt => {
            form.elements[`filter_${filt}_subs`].value = data.hasOwnProperty(`filter_${filt}_subs`) && data[`filter_${filt}_subs`] !== null ? data[`filter_${filt}_subs`] : '';
            form.elements[`filter_${filt}_exposure_sec`].value = data.hasOwnProperty(`filter_${filt}_exposure_sec`) && data[`filter_${filt}_exposure_sec`] !== null ? data[`filter_${filt}_exposure_sec`] : '';
        });
        if (data.project_ids && data.project_ids.length > 0) {
            form.querySelectorAll('input[name="project_selection"]').forEach(cb => {
                cb.checked = data.project_ids.includes(cb.value);
            });
        } else {
            form.querySelectorAll('input[name="project_selection"]').forEach(cb => {
                cb.checked = false;
            });
        }
        toggleNewProjectField();
        refreshSessionFormWidgets();
    }

    // Form header: heading + muted mono meta ("15.08.2026 · CED 201"); strings come from data-* on the form
    function renderFormTitle(titleEl, heading, meta) {
        titleEl.textContent = heading;
        if (!meta) return;
        const metaEl = document.createElement('span');
        metaEl.className = 'form-detail-meta';
        metaEl.textContent = meta;
        titleEl.appendChild(metaEl);
    }

    function formatSessionDateEu(dateUtc) {
        const [y, m, d] = String(dateUtc || '').split('T')[0].split('-');
        return y && m && d ? `${d}.${m}.${y}` : '';
    }

    function renderEditFormTitle(form, titleEl, data) {
        const meta = [formatSessionDateEu(data.date_utc), form.dataset.objectId].filter(Boolean).join(' · ');
        renderFormTitle(titleEl, form.dataset.editHeading || 'Editing session', meta);
    }

    // --- Form-open state: "Unsaved changes" marker + " · editing" on the active sidebar row ---
    function setUnsavedMarker(show) {
        const marker = document.querySelector('#journal-detail-form .form-unsaved-marker');
        if (marker) marker.hidden = !show;
    }

    function setSidebarEditingRow(isEditing) {
        document.querySelectorAll('.clickable-session-row.is-edit-target').forEach(r => r.classList.remove('is-edit-target'));
        if (!isEditing) return;
        const row = document.querySelector('.clickable-session-row.current-session-item');
        const loc = row && row.querySelector('.session-row-location');
        if (!loc) return;
        if (!loc.querySelector('.session-row-editing')) {
            const suffix = document.createElement('span');
            suffix.className = 'session-row-editing';
            suffix.textContent = ' · ' + jt('editing', 'editing');
            loc.appendChild(suffix);
        }
        row.classList.add('is-edit-target');
    }

    // Not edits: the project filter box, and the custom filter name (saved by its own request)
    const UNSAVED_IGNORE = '.project-picker-filter, #custom-filter-name-input';

    function attachUnsavedChangesListeners() {
        // Delegated: the form lives inside .session-detail-column, which loadSessionViaAjax replaces
        const markDirty = function(e) {
            if (!(e.target instanceof Element) || !e.target.closest('#journal-detail-form')) return;
            if (e.target.matches(UNSAVED_IGNORE)) return;
            setUnsavedMarker(true);
        };
        document.addEventListener('input', markDirty);
        document.addEventListener('change', markDirty);
        // Trix: count only edits made while focused (loadHTML during populate also fires trix-change)
        document.addEventListener('trix-change', function(e) {
            if (document.activeElement === e.target) markDirty(e);
        });
        document.addEventListener('journal:draft-saved', function() { setUnsavedMarker(false); });
    }

    function setupAddMode() {
        const wrapper = document.getElementById('session-detail-wrapper');
        const form = document.getElementById('journal-detail-form');
        const formDetailTitle = document.getElementById('form-detail-title');
        const submitButton = document.getElementById('form-submit-button');
        const cancelButton = document.getElementById('form-cancel-button');

        if (!wrapper || !form || !formDetailTitle || !submitButton || !cancelButton) return;

        // Hide ALL view modes (session and project)
        document.querySelectorAll('.view-mode, #journal-project-view-wrapper').forEach(el => el.style.display = 'none');

        // Hide Project Add Form if active
        const projAdd = document.getElementById('journal-project-add-mode');
        if(projAdd) projAdd.style.display = 'none';

        const initialDetailHeader = wrapper.querySelector('.detail-header:not(form .detail-header)');
        if(initialDetailHeader) initialDetailHeader.style.display = 'none';
        const placeholder = wrapper.querySelector('p.view-mode');
        if(placeholder) placeholder.style.display = 'none';

        form.style.display = 'block';
        wrapper.classList.remove('is-editing');
        wrapper.classList.add('is-adding');
        showFormTab('overview');

        form.reset();
        // reset() restores the server-rendered usable counts: a new session starts unsorted
        form.querySelectorAll('.filter-usable-input').forEach(input => { input.value = ''; });
        const journalEditor = document.getElementById('journal-notes-editor');
        if (journalEditor && journalEditor.editor) journalEditor.editor.loadHTML('');

        // Note: These values will be populated by Jinja template context
        // They can't be dynamically set here without server-side context
        const formActionUrl = form.getAttribute('data-add-url');
        if (formActionUrl) form.action = formActionUrl;

        form.elements.session_id.value = '';

        const todayDate = form.getAttribute('data-today-date');
        if (todayDate) form.elements.session_date.value = todayDate;

        const defaultLocation = form.getAttribute('data-default-location');
        if (defaultLocation) form.elements.location_name.value = defaultLocation;

        form.querySelectorAll('input[name="project_selection"]').forEach(cb => {
            cb.checked = false;
        });
        const showNewToggle = document.getElementById('show_new_project_toggle');
        if (showNewToggle) showNewToggle.checked = false;

        const deleteCheckbox = form.elements['delete_session_image']; if (deleteCheckbox) deleteCheckbox.checked = false;
        const fileInput = form.elements['session_image']; if(fileInput) fileInput.value = '';

        renderFormTitle(formDetailTitle, form.dataset.newHeading || window.t('add_new_session'), form.dataset.objectId);
        setUnsavedMarker(false);
        setSidebarEditingRow(false);

        cancelButton.onclick = cancelForm;

        updateMoonData();
        toggleNewProjectField();
        refreshSessionFormWidgets();
    }

    // Add mode is always rendered by the server (?add=true) so the form never
    // inherits the viewed session's values, rig, custom filters or uploaded logs.
    function navigateToAddMode() {
        const url = new URL(window.location.href);
        url.searchParams.delete('edit');
        url.searchParams.set('tab', 'journal');
        url.searchParams.set('add', 'true');
        window.location.href = url.toString();
    }

    function setupEditMode() {
        console.log('[setupEditMode] Called!');
        console.log('[setupEditMode] window.selectedSessionData:', window.selectedSessionData);
        const wrapper = document.getElementById('session-detail-wrapper');
        const form = document.getElementById('journal-detail-form');
        const formDetailTitle = document.getElementById('form-detail-title');
        const submitButton = document.getElementById('form-submit-button');
        const cancelButton = document.getElementById('form-cancel-button');

        if (!wrapper || !form || !formDetailTitle || !submitButton || !cancelButton) return;

        document.querySelectorAll('.view-mode').forEach(el => el.style.display = 'none');
        const initialDetailHeader = wrapper.querySelector('.detail-header:not(form .detail-header)');
        if(initialDetailHeader) initialDetailHeader.style.display = 'none';

        form.style.display = 'block';
        wrapper.classList.add('is-editing');
        wrapper.classList.remove('is-adding');
        showFormTab('overview');

        if (window.selectedSessionData) {
            renderEditFormTitle(form, formDetailTitle, window.selectedSessionData);
            form.action = `/journal/edit/${window.selectedSessionData.id}`;
            form.elements.session_id.value = window.selectedSessionData.id;
            form.elements.session_date.value = window.selectedSessionData.date_utc.split('T')[0];
            form.elements.location_name.value = window.selectedSessionData.location_name;
            console.log('[setupEditMode] Calling populateEditForm...');
            populateEditForm(window.selectedSessionData);
            updateMoonData({ keepExisting: true });
        } else {
            console.error('[setupEditMode] No selectedSessionData found!');
        }
        setUnsavedMarker(false);
        setSidebarEditingRow(true);

        cancelButton.onclick = cancelForm;
    }

    function cancelForm() {
        // Remove 'edit'/'add' parameters to ensure we return to View Mode (fixes loop after Duplicate)
        const url = new URL(window.location.href);
        url.searchParams.delete('edit');
        url.searchParams.delete('add');
        window.location.href = url.toString();
    }

    async function updateMoonData(options) {
        // keepExisting: only fill empty moon fields (Edit mode); listeners pass an Event, which never counts as options
        const keepExisting = !!(options && !(options instanceof Event) && options.keepExisting);
        const dateInput = document.getElementById('session_date');
        const locationSelect = document.getElementById('location_name');
        if (!dateInput || !locationSelect) return;

        const date = dateInput.value;
        const selectedOption = locationSelect.options[locationSelect.selectedIndex];
        const illumInput = document.getElementById('moon_illumination_session');
        const sepInput = document.getElementById('moon_angular_separation_session');

        if (!date || !selectedOption || !selectedOption.dataset.lat) return;

        const lat = selectedOption.dataset.lat;
        const lon = selectedOption.dataset.lon;
        const tz = selectedOption.dataset.tz;

        // Get RA/DEC from data attributes on the form
        const form = document.getElementById('journal-detail-form');
        const ra = form ? form.getAttribute('data-object-ra') : '';
        const dec = form ? form.getAttribute('data-object-dec') : '';

        if (!ra || !dec) return;

        const apiUrl = `/api/get_moon_data?date=${date}&lat=${lat}&lon=${lon}&ra=${ra}&dec=${dec}&tz=${encodeURIComponent(tz)}`;
        try {
            const response = await fetch(apiUrl);
            if (!response.ok) throw new Error('Network response was not ok');
            const data = await response.json();

            if (data.status === 'success') {
                if (!keepExisting || illumInput.value === '') {
                    illumInput.value = data.moon_illumination !== null ? data.moon_illumination : '';
                }
                if (!keepExisting || sepInput.value === '') {
                    sepInput.value = data.angular_separation !== null ? data.angular_separation : '';
                }

                // Store duration globally for calculation
                window.currentObsDurationMinutes = data.observable_duration_min || 0;

                // Trigger recalculation for all existing inputs
                triggerAllMaxSubsCalculations();
            }
        } catch (error) {
            console.error('Failed to fetch moon data:', error);
        }
    }

    // Helper: Calculate total integration time currently scheduled by other fields
    function getUsedTimeSeconds(excludeKey) {
        let usedSeconds = 0;

        // Helper to add time if not the excluded key
        const addTime = (subsName, expName, currentKey) => {
            if (currentKey === excludeKey) return;
            const subs = parseFloat(document.querySelector(`input[name="${subsName}"]`)?.value) || 0;
            const exp = parseFloat(document.querySelector(`input[name="${expName}"]`)?.value) || 0;
            usedSeconds += (subs * exp);
        };

        // Check Main
        addTime('number_of_subs_light', 'exposure_time_per_sub_sec', 'main');

        // Check Mono Filters (fixed)
        ['L', 'R', 'G', 'B', 'Ha', 'OIII', 'SII'].forEach(k => {
            addTime(`filter_${k}_subs`, `filter_${k}_exposure_sec`, k);
        });

        // Check Custom Filters (dynamic)
        const customRows = document.querySelectorAll('.custom-filter-row');
        customRows.forEach(row => {
            const key = row.dataset.filterKey;
            if (key) {
                addTime(`filter_${key}_subs`, `filter_${key}_exposure_sec`, key);
            }
        });

        return usedSeconds;
    }

    // New Helper: Calculate Max Subs with Deduction and Efficiency
    function calculateMaxSubs(exposureSec, targetSpanId, filterKey) {
        const span = document.getElementById(targetSpanId);
        if (!span) return;

        const durationMin = window.currentObsDurationMinutes || 0;
        const exp = parseFloat(exposureSec);

        if (durationMin > 0 && exp > 0) {
            const totalAvailableSeconds = durationMin * 60;
            const usedSeconds = getUsedTimeSeconds(filterKey); // Get time used by *other* fields

            // Calculate remaining time for *this* field
            const remainingSeconds = Math.max(0, totalAvailableSeconds - usedSeconds);

            // Theoretical Max
            const maxSubs = Math.floor(remainingSeconds / exp);

            // Realistic Max (Efficiency factor ~85% for dither/meridian flip/readout)
            const efficiencyFactor = 0.85;
            const realSubs = Math.floor((remainingSeconds * efficiencyFactor) / exp);

            if (maxSubs > 0) {
                span.innerHTML = `(Max <span style="font-weight:600;">${maxSubs}</span> | Real <span style="font-weight:600;">${realSubs}</span>)`;
                span.title = `Based on ${durationMin}m total window minus other active filters. Real assumes ~15% overhead for meridian flip, dithering etc.`;
            } else {
                span.textContent = '(Time Limit Reached)';
                span.style.color = 'var(--danger-color)'; // Red warning
            }
        } else {
            span.textContent = '';
        }
    }

    function triggerAllMaxSubsCalculations() {
        // Main Exposure
        const mainExp = document.querySelector('input[name="exposure_time_per_sub_sec"]');
        if (mainExp) calculateMaxSubs(mainExp.value, 'max-subs-main', 'main');

        // Mono Filters (fixed)
        const monoFilters = ['L', 'R', 'G', 'B', 'Ha', 'OIII', 'SII'];
        monoFilters.forEach(key => {
            const input = document.querySelector(`input[name="filter_${key}_exposure_sec"]`);
            if (input) calculateMaxSubs(input.value, `max-subs-${key}`, key);
        });

        // Custom Filters (dynamic)
        const customRows = document.querySelectorAll('.custom-filter-row');
        customRows.forEach(row => {
            const key = row.dataset.filterKey;
            if (key) {
                const input = row.querySelector(`input[name="filter_${key}_exposure_sec"]`);
                if (input) calculateMaxSubs(input.value, `max-subs-${key}`, key);
            }
        });
    }

    // Expose globally for inline scripts (e.g., custom filter add/remove)
    window.triggerAllMaxSubsCalculations = triggerAllMaxSubsCalculations;

    function toggleNewProjectField() {
        const newProjectGroup = document.getElementById('new_project_name_group');
        const showNewToggle = document.getElementById('show_new_project_toggle');
        if (newProjectGroup && showNewToggle) {
            newProjectGroup.style.display = showNewToggle.checked ? 'block' : 'none';
            if (!showNewToggle.checked) {
                const nameInput = newProjectGroup.querySelector('input[name="new_project_name"]');
                if (nameInput) nameInput.value = '';
            }
        }
    }

    // --- Session form widgets: project chips, filter exposure table, star rating ---
    // Display only: the existing form inputs stay the source of truth and keep their names.

    function jt(key, fallback) {
        return (typeof journalI18n !== 'undefined' && journalI18n[key]) || fallback;
    }

    function chipRemoveIcon() {
        const NS = 'http://www.w3.org/2000/svg';
        const svg = document.createElementNS(NS, 'svg');
        svg.setAttribute('viewBox', '0 0 12 12');
        svg.setAttribute('width', '12');
        svg.setAttribute('height', '12');
        svg.setAttribute('fill', 'none');
        svg.setAttribute('aria-hidden', 'true');
        const path = document.createElementNS(NS, 'path');
        path.setAttribute('d', 'M3 3l6 6M9 3l-6 6');
        path.setAttribute('stroke', 'currentColor');
        path.setAttribute('stroke-width', '1.6');
        path.setAttribute('stroke-linecap', 'round');
        svg.appendChild(path);
        return svg;
    }

    function renderProjectChips() {
        const form = document.getElementById('journal-detail-form');
        const chips = form && form.querySelector('.project-chips');
        if (!chips) return;
        chips.textContent = '';
        const checked = form.querySelectorAll('input[name="project_selection"]:checked:not(#show_new_project_toggle)');
        checked.forEach(cb => {
            const name = (cb.closest('label')?.textContent || '').trim();
            const chip = document.createElement('span');
            chip.className = 'project-chip';
            chip.textContent = name;
            const removeBtn = document.createElement('button');
            removeBtn.type = 'button';
            removeBtn.className = 'project-chip-remove';
            removeBtn.dataset.projectId = cb.value;
            removeBtn.setAttribute('aria-label', jt('removeProject', 'Remove {name}').replace('{name}', name));
            removeBtn.appendChild(chipRemoveIcon());
            chip.appendChild(removeBtn);
            chips.appendChild(chip);
        });

        const newToggle = document.getElementById('show_new_project_toggle');
        const creatingNew = !!(newToggle && newToggle.checked);
        if (!checked.length && !creatingNew) {
            const empty = document.createElement('span');
            empty.className = 'project-chips-empty';
            empty.textContent = jt('noProjectLinked', 'No project linked');
            chips.appendChild(empty);
        }
        const newBtn = form.querySelector('[data-project-picker="new-project"]');
        if (newBtn) {
            newBtn.classList.toggle('is-active', creatingNew);
            newBtn.setAttribute('aria-pressed', creatingNew ? 'true' : 'false');
        }
    }

    function filterProjectGrid(filterInput) {
        const panel = filterInput.closest('.project-picker-panel');
        if (!panel) return;
        const term = filterInput.value.trim().toLowerCase();
        panel.querySelectorAll('input[name="project_selection"]:not(#show_new_project_toggle)').forEach(cb => {
            const label = cb.closest('label');
            if (label) label.classList.toggle('is-filtered-out', !!term && !label.textContent.toLowerCase().includes(term));
        });
    }

    function filterRowHasValues(row) {
        return Array.from(row.querySelectorAll('input[type="number"]')).some(input => input.value.trim() !== '');
    }

    // Whole minutes as "6h 30m", "10h" or "45m"
    function formatIntegration(seconds) {
        const totalMin = Math.round(seconds / 60);
        const h = Math.floor(totalMin / 60);
        const m = totalMin % 60;
        if (h && m) return `${h}h ${m}m`;
        return h ? `${h}h` : `${m}m`;
    }

    // --- Usable subs: inputs carry data-usable-for (the subs field's name) and, outside the
    // filter table, data-usable-exp (the exposure field's name). Empty = not sorted: all subs count.

    function usableFieldValue(form, name) {
        const field = name && form ? form.elements[name] : null;
        return field && typeof field.value === 'string' ? field.value.trim() : '';
    }

    // {subs, exp, usableSubs (null = not sorted)} of one usable input
    function usableFigures(input) {
        const form = input.form;
        const row = input.closest('.filter-exp-row');
        const subs = parseInt(usableFieldValue(form, input.dataset.usableFor), 10) || 0;
        const expRaw = row
            ? (row.querySelector('input[name$="_exposure_sec"]')?.value || '')
            : usableFieldValue(form, input.dataset.usableExp);
        const exp = parseFloat(expRaw) || 0;
        const raw = input.value.trim();
        const parsed = parseInt(raw, 10);
        const usableSubs = raw === '' || isNaN(parsed) || parsed < 0 ? null : Math.min(parsed, subs);
        return { subs: Math.max(subs, 0), exp: Math.max(exp, 0), usableSubs };
    }

    // Placeholder and max follow the subs taken
    function syncUsableInputs() {
        document.querySelectorAll('#journal-detail-form .filter-usable-input').forEach(input => {
            const subsRaw = usableFieldValue(input.form, input.dataset.usableFor);
            const subs = parseInt(subsRaw, 10);
            if (subsRaw !== '' && !isNaN(subs) && subs >= 0) {
                input.placeholder = String(subs);
                input.max = String(subs);
            } else {
                input.placeholder = '';
                input.removeAttribute('max');
            }
        });
    }

    // "2h 30m" or "2h 30m → 2h 10m" (arrow muted) into a readout element
    function renderUsableReadout(el, capturedSec, usableSec, sorted) {
        el.textContent = formatIntegration(capturedSec);
        if (!sorted) return;
        const arrow = document.createElement('span');
        arrow.className = 'usable-arrow';
        arrow.textContent = ' → ';
        el.appendChild(arrow);
        el.appendChild(document.createTextNode(formatIntegration(usableSec)));
    }

    function updateFilterRowTotal(row) {
        const cell = row.querySelector('.filter-exp-total');
        if (!cell) return;
        const subs = parseFloat(row.querySelector('input[name$="_subs"]')?.value) || 0;
        const exp = parseFloat(row.querySelector('input[name$="_exposure_sec"]')?.value) || 0;
        if (!(subs > 0 && exp > 0)) {
            cell.textContent = '–';
            return;
        }
        const usableInput = row.querySelector('.filter-usable-input');
        const fig = usableInput ? usableFigures(usableInput) : { usableSubs: null };
        const sorted = fig.usableSubs !== null;
        renderUsableReadout(cell, subs * exp, sorted ? fig.usableSubs * exp : 0, sorted);
    }

    // Light line and session total under the table
    function updateUsableReadouts() {
        const form = document.getElementById('journal-detail-form');
        if (!form) return;
        let captured = 0, usable = 0, anySorted = false;
        let light = null;
        form.querySelectorAll('.filter-usable-input').forEach(input => {
            const fig = usableFigures(input);
            const cap = fig.subs * fig.exp;
            const use = fig.usableSubs === null ? cap : fig.usableSubs * fig.exp;
            captured += cap;
            usable += use;
            if (fig.usableSubs !== null && cap > 0) anySorted = true;
            if (!input.closest('.filter-exp-row')) light = { cap, use, sorted: fig.usableSubs !== null };
        });
        const lightLine = form.querySelector('[data-usable-line="light"]');
        if (lightLine) {
            const show = !!(light && light.cap > 0);
            lightLine.hidden = !show;
            if (show) renderUsableReadout(lightLine.querySelector('.filter-usable-figures'), light.cap, light.use, light.sorted);
        }
        const totalLine = form.querySelector('[data-usable-line="total"]');
        if (totalLine) {
            totalLine.hidden = !(captured > 0);
            if (captured > 0) renderUsableReadout(totalLine.querySelector('.filter-usable-figures'), captured, usable, anySorted);
        }
    }

    // Totals + empty state; leaves row visibility alone (rows the user just revealed stay open)
    function updateFilterTableState() {
        const table = document.getElementById('filter-exposure-table');
        if (!table) return;
        const rows = Array.from(table.querySelectorAll('.filter-exp-row'));
        rows.forEach(updateFilterRowTotal);
        table.classList.toggle('is-empty', !rows.some(row => !row.classList.contains('filter-exp-row--hidden')));
    }

    // Visibility from the input values: after populate, add-mode reset and the AJAX swap
    function resetFilterRowVisibility() {
        const table = document.getElementById('filter-exposure-table');
        if (!table) return;
        table.querySelectorAll('.filter-exp-row').forEach(row => {
            row.classList.toggle('filter-exp-row--hidden', !filterRowHasValues(row));
        });
        const customAdd = document.querySelector('#journal-detail-form .custom-filter-add');
        if (customAdd) customAdd.hidden = true;
        closeFilterAddMenu();
        updateFilterTableState();
    }

    function closeFilterAddMenu() {
        const menu = document.querySelector('#journal-detail-form .filter-add-menu');
        const toggle = document.querySelector('#journal-detail-form .filter-add-toggle');
        if (menu) menu.hidden = true;
        if (toggle) toggle.setAttribute('aria-expanded', 'false');
    }

    function openFilterAddMenu(toggle) {
        const menu = toggle.parentElement.querySelector('.filter-add-menu');
        const items = menu && menu.querySelector('.filter-add-menu-items');
        if (!items) return;
        items.textContent = '';
        document.querySelectorAll('#filter-exposure-table .filter-exp-row.filter-exp-row--hidden').forEach(row => {
            const item = document.createElement('button');
            item.type = 'button';
            item.setAttribute('role', 'menuitem');
            if (row.dataset.standardFilter) item.dataset.revealStandard = row.dataset.standardFilter;
            else item.dataset.revealCustom = row.dataset.filterKey;
            item.textContent = (row.querySelector('label')?.textContent || '').trim();
            items.appendChild(item);
        });
        menu.hidden = false;
        // Open upward if the menu doesn't fit between the toggle and the bottom of the
        // clipping detail card / viewport; direction is re-measured on every open
        menu.classList.remove('filter-add-menu--up');
        const card = toggle.closest('.session-detail-column');
        const t = toggle.getBoundingClientRect();
        const c = card ? card.getBoundingClientRect() : { top: 0, bottom: window.innerHeight };
        const spaceBelow = Math.min(c.bottom, window.innerHeight) - t.bottom - 4;
        const spaceAbove = t.top - Math.max(c.top, 0) - 4;
        if (menu.offsetHeight > spaceBelow && spaceAbove > spaceBelow) {
            menu.classList.add('filter-add-menu--up');
        }
        toggle.setAttribute('aria-expanded', 'true');
        menu.querySelector('button')?.focus();
    }

    function updateStarRatingValue() {
        const out = document.querySelector('#journal-detail-form .star-rating-value');
        if (!out) return;
        const checked = document.querySelector('#journal-detail-form .star-rating input:checked');
        out.textContent = checked ? `${checked.value} / 5` : (out.dataset.emptyText || '');
    }

    function refreshSessionFormWidgets() {
        const filterInput = document.querySelector('#journal-detail-form .project-picker-filter');
        if (filterInput) {
            filterInput.value = '';
            filterProjectGrid(filterInput);
        }
        renderProjectChips();
        syncUsableInputs();
        resetFilterRowVisibility();
        updateUsableReadouts();
        updateStarRatingValue();
        syncAllFileCards();
        updateGuidingRmsHint();
    }

    // Guiding RMS quality bands as fractions of the rig's image scale (″/px).
    const GUIDING_RMS_FACTORS = [1/3, 0.5, 1.0, 1.5];
    const GUIDING_RMS_MIN_SCALE = 1.0;

    function updateGuidingRmsHint() {
        const hint = document.getElementById('guiding-rms-hint');
        if (!hint) return;

        const rigSelector = document.getElementById('rig-selector-edit');
        const rmsInput = document.getElementById('guiding_rms_avg_arcsec');

        // Scale comes from the selected rig; the saved session's snapshot covers
        // rigs that no longer exist in availableRigs.
        let scale = null;
        if (rigSelector && rigSelector.value) {
            const rig = (window.availableRigs || []).find(r => String(r.rig_id) === String(rigSelector.value));
            if (rig) {
                scale = rig.image_scale;
            } else if (window.selectedSessionData) {
                scale = window.selectedSessionData.rig_scale_snapshot;
            }
        }
        scale = Number(scale) || 0;
        if (!(scale > 0)) {
            hint.textContent = '';
            hint.hidden = true;
            return;
        }

        // Rounded to 2 decimals; the rounded values drive both display and comparison.
        const limits = GUIDING_RMS_FACTORS.map(f => Math.round(Math.max(scale, GUIDING_RMS_MIN_SCALE) * f * 100) / 100);
        const bands = [
            { key: 'guidingExcellent', label: 'Excellent', limit: limits[0], op: '≤' },
            { key: 'guidingGood', label: 'Good', limit: limits[1], op: '≤' },
            { key: 'guidingAcceptable', label: 'Acceptable', limit: limits[2], op: '≤' },
            { key: 'guidingBorderline', label: 'Borderline', limit: limits[3], op: '≤' },
            { key: 'guidingUnusable', label: 'Unusable', limit: limits[3], op: '>' }
        ];

        // First band whose limit the entered RMS does not exceed; above all → Unusable.
        const rms = rmsInput ? parseFloat(rmsInput.value) : NaN;
        let activeIndex = -1;
        if (isFinite(rms) && rms > 0) {
            for (let i = 0; i < limits.length; i++) {
                if (rms <= limits[i]) { activeIndex = i; break; }
            }
            if (activeIndex === -1) activeIndex = bands.length - 1;
        }

        hint.textContent = '';
        bands.forEach((band, i) => {
            if (i > 0) hint.appendChild(document.createTextNode(' · '));
            const span = document.createElement('span');
            span.textContent = `${jt(band.key, band.label)} ${band.op}${band.limit.toFixed(2)}″`;
            if (i === activeIndex) span.classList.add('is-active');
            hint.appendChild(span);
        });
        hint.hidden = false;
    }

    // --- Logs & Files cards: display only; the hidden file input and delete_* checkbox are submitted ---

    function syncFileCard(card) {
        const input = card.querySelector('[data-file-input]');
        const del = card.querySelector('[data-file-delete]');
        const nameText = card.querySelector('[data-file-name]');
        const picked = input && input.files && input.files[0];
        const removed = !!(del && del.checked);
        const storedName = nameText ? nameText.dataset.storedName : '';
        if (nameText) nameText.textContent = picked ? picked.name : storedName;
        const nameRow = card.querySelector('.session-file-name');
        if (nameRow) nameRow.hidden = !picked && !storedName;
        const newTag = card.querySelector('.session-file-new');
        if (newTag) newTag.hidden = !picked;
        card.classList.toggle('is-picked', !!picked);
        card.classList.toggle('is-removed', removed);
        const removeBtn = card.querySelector('[data-file-remove]');
        if (removeBtn) {
            removeBtn.textContent = removed ? removeBtn.dataset.labelUndo : removeBtn.dataset.labelRemove;
            removeBtn.setAttribute('aria-pressed', removed ? 'true' : 'false');
        }
    }

    function syncAllFileCards() {
        document.querySelectorAll('#journal-detail-form [data-file-card]').forEach(syncFileCard);
    }

    // Expose for the inline custom-filter add/remove script
    window.updateFilterExposureTable = function() {
        syncUsableInputs();
        updateFilterTableState();
        updateUsableReadouts();
    };

    function setStarRating(radio) {
        radio.checked = true;
        radio.focus();
        radio.dispatchEvent(new Event('change', { bubbles: true }));
    }

    function attachSessionFormWidgetListeners() {
        // All delegated: the form lives inside .session-detail-column, which loadSessionViaAjax replaces
        document.addEventListener('change', function(e) {
            if (e.target.matches('#journal-detail-form input[name="project_selection"]')) renderProjectChips();
            else if (e.target.matches('#journal-detail-form .star-rating input[type="radio"]')) updateStarRatingValue();
            else if (e.target.matches('#journal-detail-form [data-file-input]')) {
                // Replace and Remove are mutually exclusive: picking a file unmarks Remove
                const card = e.target.closest('[data-file-card]');
                const del = card.querySelector('[data-file-delete]');
                if (del && e.target.files.length) del.checked = false;
                syncFileCard(card);
            }
        });

        // form.reset() (Add mode) clears inputs after the event fires
        document.addEventListener('reset', function(e) {
            if (e.target.id === 'journal-detail-form') setTimeout(syncAllFileCards, 0);
        });

        document.addEventListener('input', function(e) {
            if (e.target.matches('#journal-detail-form .project-picker-filter')) {
                filterProjectGrid(e.target);
                return;
            }
            const row = e.target.closest('#filter-exposure-table .filter-exp-row');
            if (row) updateFilterRowTotal(row);
            if (e.target.matches('#journal-detail-form input[type="number"]')) {
                syncUsableInputs();
                updateUsableReadouts();
            }
        });

        document.addEventListener('click', function(e) {
            const inMenuWrap = e.target.closest('#journal-detail-form .filter-add-menu-wrap');
            if (!inMenuWrap) closeFilterAddMenu();

            const chipRemove = e.target.closest('#journal-detail-form .project-chip-remove');
            if (chipRemove) {
                const form = document.getElementById('journal-detail-form');
                const cb = form.querySelector(`input[name="project_selection"][value="${CSS.escape(chipRemove.dataset.projectId)}"]`);
                if (cb) {
                    cb.checked = false;
                    cb.dispatchEvent(new Event('change', { bubbles: true }));
                }
                return;
            }

            const filePick = e.target.closest('#journal-detail-form [data-file-pick]');
            if (filePick) {
                filePick.closest('[data-file-card]').querySelector('[data-file-input]').click();
                return;
            }

            const fileRemove = e.target.closest('#journal-detail-form [data-file-remove]');
            if (fileRemove) {
                const card = fileRemove.closest('[data-file-card]');
                const del = card.querySelector('[data-file-delete]');
                del.checked = !del.checked;
                if (del.checked) card.querySelector('[data-file-input]').value = '';   // marking Remove drops a picked replacement
                del.dispatchEvent(new Event('change', { bubbles: true }));             // unsaved-changes marker
                syncFileCard(card);
                return;
            }

            const pickerBtn = e.target.closest('#journal-detail-form [data-project-picker]');
            if (pickerBtn) {
                if (pickerBtn.dataset.projectPicker === 'toggle-grid') {
                    const panel = pickerBtn.closest('.project-picker').querySelector('.project-picker-panel');
                    const open = panel.classList.toggle('is-open');
                    pickerBtn.setAttribute('aria-expanded', open ? 'true' : 'false');
                    if (open) panel.querySelector('.project-picker-filter')?.focus();
                } else if (pickerBtn.dataset.projectPicker === 'new-project') {
                    const newToggle = document.getElementById('show_new_project_toggle');
                    if (newToggle) {
                        newToggle.checked = !newToggle.checked;
                        newToggle.dispatchEvent(new Event('change', { bubbles: true }));
                        if (newToggle.checked) document.getElementById('new_project_name')?.focus();
                    }
                }
                return;
            }

            const addToggle = e.target.closest('#journal-detail-form .filter-add-toggle');
            if (addToggle) {
                if (addToggle.getAttribute('aria-expanded') === 'true') closeFilterAddMenu();
                else openFilterAddMenu(addToggle);
                return;
            }

            const revealItem = e.target.closest('#journal-detail-form .filter-add-menu [data-reveal-standard], #journal-detail-form .filter-add-menu [data-reveal-custom]');
            if (revealItem) {
                const selector = revealItem.dataset.revealStandard
                    ? `.filter-exp-row[data-standard-filter="${CSS.escape(revealItem.dataset.revealStandard)}"]`
                    : `.custom-filter-row[data-filter-key="${CSS.escape(revealItem.dataset.revealCustom)}"]`;
                const row = document.querySelector(`#filter-exposure-table ${selector}`);
                closeFilterAddMenu();
                if (row) {
                    row.classList.remove('filter-exp-row--hidden');
                    updateFilterTableState();
                    row.querySelector('input[type="number"]')?.focus();
                }
                return;
            }

            if (e.target.closest('#journal-detail-form .filter-add-menu [data-add-custom-filter]')) {
                closeFilterAddMenu();
                const customAdd = document.querySelector('#journal-detail-form .custom-filter-add');
                if (customAdd) {
                    customAdd.hidden = false;
                    document.getElementById('custom-filter-name-input')?.focus();
                }
                return;
            }

            const clearBtn = e.target.closest('#filter-exposure-table .filter-exp-clear-btn');
            if (clearBtn) {
                const row = clearBtn.closest('.filter-exp-row');
                row.querySelectorAll('input[type="number"]').forEach(input => {
                    input.value = '';
                    input.dispatchEvent(new Event('input', { bubbles: true })); // Max/Real recalculation
                });
                row.classList.add('filter-exp-row--hidden');
                updateFilterTableState();
                return;
            }

            // Star rating: clicking the selected star again clears the rating
            const star = e.target.closest('#journal-detail-form .star-rating input[type="radio"]');
            if (star) {
                if (star.dataset.wasChecked === '1') {
                    star.checked = false;
                    star.dispatchEvent(new Event('change', { bubbles: true }));
                }
                star.dataset.wasChecked = '';
            }
        });

        // Record the pre-click state (click fires after the radio is already checked)
        document.addEventListener('pointerdown', function(e) {
            const starLabel = e.target.closest('#journal-detail-form .star-rating label');
            if (!starLabel) return;
            const radio = document.getElementById(starLabel.htmlFor);
            if (radio) radio.dataset.wasChecked = radio.checked ? '1' : '';
        });

        document.addEventListener('keydown', function(e) {
            if (e.key === 'Escape' && e.target.closest('#journal-detail-form .filter-add-menu-wrap')) {
                closeFilterAddMenu();
                document.querySelector('#journal-detail-form .filter-add-toggle')?.focus();
                return;
            }
            // The filter box has no name, but Enter in it would still submit the form
            if (e.key === 'Enter' && e.target.matches('#journal-detail-form .project-picker-filter')) {
                e.preventDefault();
                return;
            }
            // Star rating: DOM order is 5..1 (row-reverse), so map arrows to the visual order
            const star = e.target.closest('#journal-detail-form .star-rating input[type="radio"]');
            if (!star) return;
            const group = star.closest('.star-rating');
            const current = parseInt(group.querySelector('input:checked')?.value || '0', 10);
            let next = null;
            if (e.key === 'ArrowRight' || e.key === 'ArrowUp') next = Math.min(5, current + 1);
            else if (e.key === 'ArrowLeft' || e.key === 'ArrowDown') next = Math.max(1, current - 1);
            else if (e.key === 'Backspace' || e.key === 'Delete' || e.key === '0') {
                e.preventDefault();
                group.querySelectorAll('input').forEach(r => { r.checked = false; });
                star.dispatchEvent(new Event('change', { bubbles: true }));
                return;
            }
            if (next === null) return;
            e.preventDefault();
            const target = group.querySelector(`input[value="${next}"]`);
            if (target) setStarRating(target);
        });
    }

    // --- Rig Info Modal Functions ---

    function buildRigInfoHTML(rig) {
        // Spec lines — equipment
        const specLines = [
            rig.telescope_name  ? `Telescope: ${rig.telescope_name}` : null,
            rig.camera_name     ? `Camera: ${rig.camera_name}` : null,
            rig.reducer_name    ? `Reducer/Extender: ${rig.reducer_name}` : null,
        ];

        // Guiding line
        if (rig.guide_is_oag && rig.guide_camera_name) {
            specLines.push(`Guiding: OAG + ${rig.guide_camera_name}`);
        } else if (rig.guide_telescope_name || rig.guide_camera_name) {
            const parts = [rig.guide_telescope_name, rig.guide_camera_name].filter(Boolean);
            specLines.push(`Guiding: ${parts.join(' + ')}`);
        }

        const specsHTML = specLines.filter(Boolean)
            .map(l => `<div>${l}</div>`).join('');

        // Computed lines — optics
        const computedLines = [
            rig.effective_focal_length  ? `Effective FL: ${rig.effective_focal_length} mm` : null,
            rig.f_ratio                 ? `F-Ratio: f/${rig.f_ratio}` : null,
            rig.image_scale             ? `Image Scale: ${rig.image_scale} "/px` : null,
            rig.fov_w_arcmin && rig.fov_h_arcmin ? `Field of View: ${rig.fov_w_arcmin}' × ${rig.fov_h_arcmin}'` : null,
        ].filter(Boolean).map(l => `<div>${l}</div>`).join('');

        // Dither line
        const rec = rig.dither_recommendation;
        const ditherHTML = (rec && rec.recommended_pixels)
            ? `<div class="rig-dither-line" style="margin-top:8px;">
                 Guide-cam dither: <strong>${rec.recommended_pixels} px</strong>
               </div>`
            : '';

        return `
            <div style="margin-bottom:10px; line-height:1.75;">${specsHTML}</div>
            ${computedLines
                ? `<div style="border-top:1px solid var(--border-light);
                               padding-top:8px; margin-top:4px; line-height:1.75;">
                     ${computedLines}
                   </div>`
                : ''}
            ${ditherHTML}
        `;
    }

    function openRigInfoModal() {
        if (!currentRigData) return;
        document.getElementById('rig-info-modal-title').textContent = currentRigData.rig_name || '';
        document.getElementById('rig-info-modal-body').innerHTML = buildRigInfoHTML(currentRigData);
        document.getElementById('rig-info-modal-overlay').style.display = 'flex';
    }

    function closeRigInfoModal() {
        const overlay = document.getElementById('rig-info-modal-overlay');
        if (overlay) {
            overlay.style.display = 'none';
        }
    }

    // Rig selection handler - auto-populate guiding equipment and dither hint
    async function handleRigSelectionChange(e) {
        const rigId = e.target.value;
        const guidingField = document.getElementById('guiding_equipment');
        const ditherHint = document.getElementById('dither-hint');
        const ditherHintSpacer = document.getElementById('dither-hint-spacer');
        const infoBtn = document.getElementById('rig-info-btn');

        // If no rig selected, clear the hint but leave guiding field as-is
        if (!rigId) {
            currentRigData = null;
            if (ditherHint) {
                ditherHint.textContent = '';
                ditherHint.style.display = 'none';
            }
            if (ditherHintSpacer) {
                ditherHintSpacer.textContent = '';
                ditherHintSpacer.style.display = 'none';
            }
            if (infoBtn) {
                infoBtn.style.display = 'none';
            }
            return;
        }

        try {
            const response = await fetch('/get_rig_data');
            if (!response.ok) throw new Error('Failed to fetch rig data');
            const data = await response.json();

            // Find the selected rig
            const rig = data.rigs && data.rigs.find(r => r.rig_id == rigId);
            if (!rig) {
                console.warn('[JOURNAL_SECTION] Rig not found:', rigId);
                return;
            }

            // Store for modal
            currentRigData = rig;

            // Auto-populate Guiding Equipment field (always update, clear if no guide equipment)
            if (guidingField) {
                let guidingStr = '';
                if (rig.guide_is_oag && rig.guide_camera_name) {
                    guidingStr = `OAG + ${rig.guide_camera_name}`;
                } else if (rig.guide_telescope_name && rig.guide_camera_name) {
                    guidingStr = `${rig.guide_telescope_name} + ${rig.guide_camera_name}`;
                } else if (rig.guide_camera_name) {
                    guidingStr = rig.guide_camera_name;
                }
                guidingField.value = guidingStr;
            }

            // Show dither recommendation hint
            if (ditherHint) {
                const rec = rig.dither_recommendation;
                if (rec && rec.recommended_pixels) {
                    const hintText = `Recommendation: ${rec.recommended_pixels} px`;
                    ditherHint.textContent = hintText;
                    ditherHint.style.display = 'inline';
                    if (ditherHintSpacer) {
                        ditherHintSpacer.textContent = hintText;
                        ditherHintSpacer.style.display = 'inline';
                    }
                } else {
                    ditherHint.textContent = '';
                    ditherHint.style.display = 'none';
                    if (ditherHintSpacer) {
                        ditherHintSpacer.textContent = '';
                        ditherHintSpacer.style.display = 'none';
                    }
                }
            }

            // Show info button
            if (infoBtn) {
                infoBtn.style.display = 'flex';
            }
        } catch (err) {
            console.error('[JOURNAL_SECTION] Error fetching rig data:', err);
        }
    }

    // Trix helper for loading content into editors (Used for Project Edit)
    function loadTrixContentJournal(editorId, htmlContent) {
        const editorElement = document.getElementById(editorId);
        if (editorElement && editorElement.editor) {
             editorElement.editor.loadHTML(htmlContent);
        } else if (editorElement) {
             const hiddenInput = document.getElementById(editorElement.getAttribute('input'));
             if (hiddenInput) {
                 hiddenInput.value = htmlContent;
             }
             editorElement.addEventListener('trix-initialize', function() {
                 editorElement.editor.loadHTML(hiddenInput.value);
             }, { once: true });
        }
    }

    function toggleJournalProjectEdit(enable) {
        const viewMode = document.getElementById('journal-project-view-mode');
        const editMode = document.getElementById('journal-project-edit-mode');

        // Select the button group in the main view header (Edit + Delete)
        const viewHeaderButtons = document.querySelector('#journal-project-view-wrapper .detail-header .action-button-group');

        if (!viewMode || !editMode) return;

        if (enable) {
            // Switch to Edit Mode
            viewMode.style.display = 'none';
            editMode.style.display = 'block';

            // Hide the Edit/Delete buttons in the main header
            if (viewHeaderButtons) viewHeaderButtons.style.display = 'none';

            // Ensure Trix editors are populated
            loadTrixContentJournal('goals-editor-journal', document.getElementById('goals-hidden-journal').value);
            loadTrixContentJournal('description-editor-journal', document.getElementById('description-hidden-journal').value);
            loadTrixContentJournal('framing-editor-journal', document.getElementById('framing-hidden-journal').value);
            loadTrixContentJournal('processing-editor-journal', document.getElementById('processing-hidden-journal').value);

        } else {
            // Switch to View Mode
            viewMode.style.display = 'flex';
            editMode.style.display = 'none';

            // Show the Edit/Delete buttons again
            if (viewHeaderButtons) viewHeaderButtons.style.display = 'flex';
        }
    }

    function setupAddProjectMode() {
        const wrapper = document.getElementById('session-detail-wrapper');
        const addProjDiv = document.getElementById('journal-project-add-mode');

        if (!wrapper || !addProjDiv) return;

        // 1. Hide View Elements
        document.querySelectorAll('.view-mode, #journal-project-view-wrapper').forEach(el => el.style.display = 'none');

        // 2. Hide Session Forms
        const sessForm = document.getElementById('journal-detail-form');
        if (sessForm) sessForm.style.display = 'none';

        // 3. Show Project Add Form
        addProjDiv.style.display = 'block';

        // 4. Hide headers
        const initialDetailHeader = wrapper.querySelector('.detail-header:not(form .detail-header)');
        if(initialDetailHeader) initialDetailHeader.style.display = 'none';

        // 5. Reset Form
        document.getElementById('journal-project-add-form').reset();
        const trix = document.getElementById('goals-editor-add');
        if(trix && trix.editor) trix.editor.loadHTML('');
    }

    // FIX: Auto-resize iframe to eliminate double scrollbars
    function resizeIframe(obj) {
        if (!obj || !obj.contentWindow) return;
        try {
            // Reset to allow shrinking if content changed, then match content height
            obj.style.height = (obj.contentWindow.document.body.scrollHeight + 50) + 'px';
        } catch(e) {
            // Fallback for safety
            console.warn("Iframe resize failed", e);
            obj.style.height = '1400px';
        }
    }

    // --- EXACT CHART GENERATOR (Uses real API & Chart.js) ---
    async function generateExactSessionChart(dateStr, locName) {
        // 1. Resolve Location Coordinates & Timezone
        // We scrape the dropdown to find the matching Lat/Lon/TZ for the session's location name
        let coords = { lat: window.NOVA_GRAPH_DATA.plotLat, lon: window.NOVA_GRAPH_DATA.plotLon, tz: window.NOVA_GRAPH_DATA.plotTz }; // Default
        const select = document.getElementById('location_name');
        if (select) {
            for (let opt of select.options) {
                if (opt.value === locName) {
                    coords = { lat: opt.dataset.lat, lon: opt.dataset.lon, tz: opt.dataset.tz };
                    break;
                }
            }
        }

        // 2. Prepare Date & API URL
        const dateObj = new Date(dateStr);
        const day = dateObj.getDate();
        const month = dateObj.getMonth() + 1;
        const year = dateObj.getFullYear();
        const objectName = window.NOVA_GRAPH_DATA.objectName;

        const apiUrl = `/api/get_plot_data/${encodeURIComponent(objectName)}?day=${day}&month=${month}&year=${year}&plot_lat=${coords.lat}&plot_lon=${coords.lon}&plot_tz=${encodeURIComponent(coords.tz)}`;

        try {
            // 3. Fetch Real Data
            const resp = await fetch(apiUrl);
            if (!resp.ok) return null;
            const data = await resp.json();

            // 4. Setup Canvas
            const canvas = document.createElement('canvas');
            canvas.width = 1000;
            canvas.height = 400; // 2.5:1 Aspect Ratio

            // 5. Replicate "Night Shade" Plugin (Gray background for day/twilight)
            const DateTime = luxon.DateTime;
            const nightShadePlugin = {
                id: 'nightShade',
                beforeDraw(chart) {
                    const {ctx, chartArea, scales} = chart;
                    if (!chartArea) return;

                    const x = scales.x;
                    const left = x.getPixelForValue(x.min);
                    const right = x.getPixelForValue(x.max);

                    // Parse times from API response
                    const baseDt = DateTime.fromISO(data.date, {zone: coords.tz});
                    const nextDt = baseDt.plus({days: 1});
                    const parseTime = (base, tStr) => {
                        if (!tStr || !tStr.includes(':')) return null;
                        const [h, m] = tStr.split(':').map(Number);
                        return base.set({hour: h, minute: m, second: 0}).toMillis();
                    };

                    // Logic: Draw gray box from Start->Dusk and Dawn->End to simulate "Night" window
                    let duskMs = parseTime(baseDt, data.sun_events.current.astronomical_dusk);
                    const sunsetMs = parseTime(baseDt, data.sun_events.current.sunset);
                    if (duskMs && sunsetMs && duskMs < sunsetMs) duskMs = parseTime(nextDt, data.sun_events.current.astronomical_dusk); // Rollover

                    const dawnMs = parseTime(nextDt, data.sun_events.next.astronomical_dawn);

                    const duskPx = duskMs ? x.getPixelForValue(duskMs) : right;
                    const dawnPx = dawnMs ? x.getPixelForValue(dawnMs) : left;

                    ctx.save();
                    ctx.fillStyle = (window.stylingUtils && window.stylingUtils.getCssVarAsRgba) ? window.stylingUtils.getCssVarAsRgba('--text-muted', '#888', 0.5) : 'rgba(211, 211, 211, 0.5)';

                    // Fill the "Daytime" areas
                    if (duskPx > left) ctx.fillRect(left, chartArea.top, duskPx - left, chartArea.height);
                    if (dawnPx < right) ctx.fillRect(dawnPx, chartArea.top, right - dawnPx, chartArea.height);
                    ctx.restore();
                }
            };

            // 6. Render Chart (Identical Config to Main View)
            const toMs = (val) => (typeof val === 'string') ? DateTime.fromISO(val, { zone: coords.tz }).toMillis() : val;

            new Chart(canvas, {
                type: 'line',
                data: {
                    labels: data.times.map(toMs),
                    datasets: [
                        {
                            label: `${objectName} Altitude`,
                            data: data.object_alt,
                            borderColor: (window.stylingUtils && window.stylingUtils.getChartLineColor) ? window.stylingUtils.getChartLineColor(0) : '#36A2EB',
                            borderWidth: 3,
                            pointRadius: 0,
                            tension: 0.1
                        },
                        {
                            label: 'Moon Altitude',
                            data: data.moon_alt,
                            borderColor: 'var(--warning-color)', // Yellow
                            borderWidth: 3,
                            pointRadius: 0,
                            tension: 0.1
                        },
                        {
                            label: 'Horizon',
                            data: Array(data.times.length).fill(0),
                            borderColor: (window.stylingUtils && window.stylingUtils.getColor) ? window.stylingUtils.getColor('--text-black', 'black') : 'black',
                            borderWidth: 2,
                            pointRadius: 0
                        }
                    ]
                },
                plugins: [nightShadePlugin],
                options: {
                    animation: false, // Instant render
                    responsive: false,
                    adapters: { date: { zone: coords.tz } },
                    scales: {
                        x: {
                            type: 'time',
                            time: { unit: 'hour', displayFormats: { hour: 'HH:mm' } },
                            grid: { color: 'rgba(128,128,128,0.5)', borderDash: [2, 2] },
                            title: { display: true, text: `Local Time (${coords.tz})` }
                        },
                        y: {
                            min: 0, max: 90,
                            title: { display: true, text: 'Altitude (°)' },
                            grid: { color: 'rgba(128,128,128,0.5)', borderDash: [2, 2] }
                        }
                    },
                    plugins: {
                        legend: { display: true, position: 'bottom' },
                        title: { display: true, text: `Visibility: ${dateStr}` }
                    }
                }
            });

            return canvas.toDataURL('image/png');

        } catch (e) {
            console.error("Report Chart Error:", e);
            return null;
        }
    }

    function showProjectTab(tabName) {
        // 1. Hide all content divs
        document.querySelectorAll('.project-tab-content').forEach(el => el.style.display = 'none');

        // 2. Remove active class from buttons
        document.querySelectorAll('.project-tab-btn').forEach(el => el.classList.remove('active'));

        // 3. Show selected content
        const content = document.getElementById(`project-${tabName}-tab`);
        if (content) content.style.display = 'block';

        // 4. Activate button
        const btn = document.querySelector(`.project-tab-btn[data-ptab="${tabName}"]`);
        if (btn) btn.classList.add('active');

        // 5. Lazy load report iframe if needed
        if (tabName === 'report') {
            const iframe = document.getElementById('project-report-frame');
            if (iframe && !iframe.src && iframe.dataset.src) {
                iframe.src = iframe.dataset.src;
            }
        }
    }

    async function loadSessionViaAjax(e, url, rowElement) {
        // Allow Ctrl/Cmd+Click to open in new tab
        if (e.ctrlKey || e.metaKey) return;

        e.preventDefault();

        // A session taken at another location: load the page for that location instead
        // (the chart's time zone is fixed at load). ?location= only drives this page;
        // the saved default location (/set_location, sessionStorage) is left alone.
        const sessionLocation = new URL(url, window.location.origin).searchParams.get('location');
        const pageLocation = window.NOVA_GRAPH_DATA && window.NOVA_GRAPH_DATA.plotLocName;
        if (sessionLocation && pageLocation && sessionLocation !== pageLocation) {
            window.location.href = url;
            return;
        }

        document.body.style.cursor = 'wait';

        // UI Feedback: Reset all highlights first
        document.querySelectorAll('.clickable-session-row').forEach(r => r.classList.remove('current-session-item'));
        document.querySelectorAll('.project-header-clickable').forEach(r => r.classList.remove('current-project-item'));
        setSidebarEditingRow(false);   // the swapped-in detail column opens in view mode

        // Apply highlight based on the type of element clicked
        if (rowElement) {
            if (rowElement.classList.contains('project-header-clickable')) {
                rowElement.classList.add('current-project-item');
            } else {
                rowElement.classList.add('current-session-item');
            }
        }

        try {
            const response = await fetch(url);
            if (!response.ok) throw new Error("Network response was not ok");

            const text = await response.text();
            const parser = new DOMParser();
            const newDoc = parser.parseFromString(text, 'text/html');

            // 1. Swap the Detail Column Content
            const newContent = newDoc.querySelector('.session-detail-column');
            const currentContent = document.querySelector('.session-detail-column');

            if (newContent && currentContent) {
                currentContent.innerHTML = newContent.innerHTML;
                refreshSessionFormWidgets();
            }

            // 1.5. Update Header Bar Elements from the AJAX response
            const headerSelectors = [
                '#date-display', '#phase-display', '#separation-display',
                '#dusk-display', '#dawn-display'
            ];
            for (const selector of headerSelectors) {
                const newEl = newDoc.querySelector(selector);
                const currentEl = document.querySelector(selector);
                if (newEl && currentEl) {
                    currentEl.textContent = newEl.textContent;
                }
            }

            // 2. Update Global State (Critical for Edit Mode to work after swap)
            const scripts = newDoc.querySelectorAll('script');
            for (let s of scripts) {
                // Extract the new session JSON data
                const match = s.textContent.match(/window\.selectedSessionData\s*=\s*(\{[\s\S]*?\});/);
                if (match && match[1]) {
                    try {
                        window.selectedSessionData = JSON.parse(match[1]);
                    } catch (err) { console.error("JSON Parse error", err); }
                    break;
                }
            }

            if (typeof window.initAskNovaButton === 'function') window.initAskNovaButton();

            // 3. Update Browser URL without reloading
            window.history.pushState({}, '', url);

            // 4. Re-initialize Tabs if needed
            if (typeof showDetailTab === 'function') {
                showDetailTab('summary');
            }

        } catch (error) {
            console.warn("AJAX Load Failed, falling back to reload:", error);
            window.location.href = url;
        } finally {
            document.body.style.cursor = 'default';
        }
    }

    // --- Project plan: targets added by colour-camera filter name ---
    // The same rule as osc_filter_plan_key (nova/helpers.py). Only used to spot a
    // duplicate while typing: the server makes the key from the submitted name.
    function planFilterKey(name) {
        const kept = Array.from(name.trim().toLowerCase().replace(/ß/g, 'ss'))
            .filter(ch => /[\p{L}\p{N}]/u.test(ch)).join('');
        return 'osc:' + (kept || 'light');
    }

    function addPlanFilterRow() {
        const template = document.getElementById('plan-new-filter-template');
        const list = document.querySelector('[data-plan-new-filters]');
        if (!template || !list) return;
        const row = template.content.firstElementChild.cloneNode(true);
        const n = Number(list.dataset.next || 0);
        list.dataset.next = n + 1;
        row.querySelector('[data-plan-new-name]').name = 'plan_new_name_' + n;
        row.querySelector('[data-plan-new-hours]').name = 'plan_new_hours_' + n;
        list.appendChild(row);
        setPlanAddMessage(false);
        row.querySelector('[data-plan-new-name]').focus();
    }

    function setPlanAddMessage(duplicate) {
        const msg = document.querySelector('[data-plan-add-msg]');
        if (msg) msg.textContent = duplicate ? msg.dataset.duplicate : '';
    }

    // Name and hours go together: one without the other would be dropped on save.
    function syncPlanFilterRow(row) {
        const name = row.querySelector('[data-plan-new-name]');
        const hours = row.querySelector('[data-plan-new-hours]');
        hours.required = name.value.trim() !== '';
        name.required = hours.value !== '';
    }

    // A filter that already has a field: go there instead of having it twice.
    function mergeDuplicatePlanFilter(row) {
        const name = row.querySelector('[data-plan-new-name]');
        const hours = row.querySelector('[data-plan-new-hours]');
        setPlanAddMessage(false);
        if (!name.value.trim()) return;
        const key = planFilterKey(name.value);
        let target = Array.from(row.closest('form').querySelectorAll('input[name^="plan_target_osc:"]'))
            .find(input => input.name === 'plan_target_' + key);
        if (!target) {
            const twin = Array.from(row.parentElement.children).find(other => other !== row
                && other.querySelector('[data-plan-new-name]').value.trim()
                && planFilterKey(other.querySelector('[data-plan-new-name]').value) === key);
            target = twin && twin.querySelector('[data-plan-new-hours]');
        }
        if (!target) return;
        if (!target.value) target.value = hours.value;
        row.remove();
        setPlanAddMessage(true);
        target.focus();
    }

    function attachPlanFilterDelegation() {
        document.addEventListener('input', function(e) {
            const row = e.target.closest('.plan-new-filter');
            if (row) syncPlanFilterRow(row);
        });
        document.addEventListener('change', function(e) {
            if (e.target.matches('[data-plan-new-name]')) {
                mergeDuplicatePlanFilter(e.target.closest('.plan-new-filter'));
            }
        });
    }

    // --- Event Delegation ---
    function attachClickDelegation() {
        document.addEventListener('click', function(e) {
            const actionBtn = e.target.closest('[data-action]');
            if (!actionBtn) return;

            const action = actionBtn.dataset.action;
            console.log('[JOURNAL_SECTION] Click action triggered:', action, actionBtn);

            switch(action) {
                case 'add-session':
                    console.log('[JOURNAL_SECTION] add-session');
                    e.preventDefault();
                    navigateToAddMode();
                    break;
                case 'add-project':
                    console.log('[JOURNAL_SECTION] add-project');
                    e.preventDefault();
                    setupAddProjectMode();
                    break;
                case 'edit-session':
                    console.log('[JOURNAL_SECTION] edit-session');
                    e.preventDefault();
                    setupEditMode();
                    break;
                case 'cancel-form':
                    console.log('[JOURNAL_SECTION] cancel-form');
                    e.preventDefault();
                    cancelForm();
                    break;
                case 'show-detail-tab':
                    console.log('[JOURNAL_SECTION] show-detail-tab:', actionBtn.dataset.tab);
                    e.preventDefault();
                    showDetailTab(actionBtn.dataset.tab);
                    break;
                case 'show-project-tab':
                    console.log('[JOURNAL_SECTION] show-project-tab:', actionBtn.dataset.ptab);
                    e.preventDefault();
                    showProjectTab(actionBtn.dataset.ptab);
                    break;
                case 'download-report':
                    console.log('[JOURNAL_SECTION] download-report:', actionBtn.dataset.filename);
                    e.preventDefault();
                    printVisibleReport(actionBtn, actionBtn.dataset.iframeId);
                    break;
                case 'toggle-project-edit':
                    console.log('[JOURNAL_SECTION] toggle-project-edit:', actionBtn.dataset.enable);
                    e.preventDefault();
                    toggleJournalProjectEdit(actionBtn.dataset.enable === 'true');
                    break;
                case 'plan-add-filter':
                    e.preventDefault();
                    addPlanFilterRow();
                    break;
                case 'plan-remove-filter':
                    e.preventDefault();
                    actionBtn.closest('.plan-new-filter').remove();
                    setPlanAddMessage(false);
                    break;
                case 'load-session':
                    console.log('[JOURNAL_SECTION] load-session:', actionBtn.dataset.url);
                    handleProjectGroupToggle(actionBtn.dataset.projectId);
                    loadSessionViaAjax(e, actionBtn.dataset.url, actionBtn);
                    break;
                case 'show-rig-info':
                    console.log('[JOURNAL_SECTION] show-rig-info');
                    openRigInfoModal();
                    break;
            }
        });
    }

    // --- Project Group Toggle (Expand/Collapse) ---
    function handleProjectGroupToggle(projectId) {
        if (!projectId) return;

        var clickedHeader = document.querySelector(
            'th[data-project-id="' + projectId + '"]'
        );
        if (!clickedHeader) return;

        var isExpanded = clickedHeader.classList.contains('project-group-expanded');
        if (isExpanded) return; // Finder-style: never collapse to zero.

        // Collapse all other expanded projects
        document.querySelectorAll('th.project-group-expanded').forEach(function(other) {
            other.classList.remove('project-group-expanded');
            other.classList.add('project-group-collapsed');
            var groupId = other.getAttribute('data-project-id');
            document.querySelectorAll(
                'tr[data-project-group="' + groupId + '"]'
            ).forEach(function(row) {
                row.style.display = 'none';
            });
        });

        // Expand the clicked project
        clickedHeader.classList.remove('project-group-collapsed');
        clickedHeader.classList.add('project-group-expanded');
        document.querySelectorAll(
            'tr[data-project-group="' + projectId + '"]'
        ).forEach(function(row) {
            row.style.display = '';
        });
    }

    function attachFormListeners() {
        // Delegated submit handlers: these forms live inside .session-detail-column,
        // which loadSessionViaAjax replaces, so bind on document instead of the form.
        document.addEventListener('submit', function(e) {
            // Journal project edit form: update hidden inputs
            if (e.target.id === 'journal-project-edit-form') {
                document.getElementById('goals-hidden-journal').value = document.getElementById('goals-editor-journal').value;
                document.getElementById('description-hidden-journal').value = document.getElementById('description-editor-journal').value;
                document.getElementById('framing-hidden-journal').value = document.getElementById('framing-editor-journal').value;
                document.getElementById('processing-hidden-journal').value = document.getElementById('processing-editor-journal').value;
            }

            // New Project Form
            if (e.target.id === 'journal-project-add-form') {
                document.getElementById('goals-hidden-add').value = document.getElementById('goals-editor-add').value;
            }
        });

        // Rig info modal click handlers (close button and backdrop - not using data-action)
        document.addEventListener('click', function(e) {
            // ✕ close button
            if (e.target.id === 'rig-info-modal-close') {
                e.preventDefault();
                closeRigInfoModal();
                return;
            }

            // Backdrop click — close
            if (e.target.id === 'rig-info-modal-overlay') {
                closeRigInfoModal();
                return;
            }
        });

        // Escape key handler to close modal
        document.addEventListener('keydown', (e) => {
            if (e.key === 'Escape') closeRigInfoModal();
        });
    }

    function attachInputListeners() {
        // Delegated change listeners for specific form fields (survive the
        // .session-detail-column swap in loadSessionViaAjax)
        document.addEventListener('change', function(e) {
            const id = e.target.id;
            if (id === 'session_date' || id === 'location_name') {
                updateMoonData(e);
            } else if (id === 'show_new_project_toggle') {
                toggleNewProjectField(e);
            } else if (id === 'rig-selector-edit') {
                // Rig selector change handler - auto-populate guiding equipment and dither hint
                handleRigSelectionChange(e);
                updateGuidingRmsHint();
            }
        });

        // Class-based delegation for calculation triggers
        document.addEventListener('input', function(e) {
            if (e.target.id === 'guiding_rms_avg_arcsec') {
                updateGuidingRmsHint();
            }
            if (e.target.classList.contains('calc-trigger')) {
                console.log('[JOURNAL_SECTION] Input calc-trigger:', e.target.name || e.target.id);
                triggerAllMaxSubsCalculations();
            }
        });
    }

    function initializeFormState() {
        const wrapper = document.getElementById('session-detail-wrapper');
        const form = document.getElementById('journal-detail-form');

        // Initial visibility & population logic
        const startInEditMode = wrapper && wrapper.classList.contains('is-editing');

        if (startInEditMode) {
            // If we loaded in edit mode (e.g. duplicate), ensure form is visible and populated
            if (form) form.style.display = 'block';
            showFormTab('overview');

            if (window.selectedSessionData) {
                const formDetailTitle = document.getElementById('form-detail-title');
                if (formDetailTitle && form) {
                    renderEditFormTitle(form, formDetailTitle, window.selectedSessionData);
                }
                if (form) {
                    form.action = `/journal/edit/${window.selectedSessionData.id}`;
                    form.elements.session_id.value = window.selectedSessionData.id;
                    form.elements.session_date.value = window.selectedSessionData.date_utc.split('T')[0];
                    if (form.elements.location_name && window.selectedSessionData.location_name) {
                        form.elements.location_name.value = window.selectedSessionData.location_name;
                    }
                }
                populateEditForm(window.selectedSessionData);
            }
        } else {
            // Standard view mode: hide the form initially
            if (form) form.style.display = 'none';
        }

         if (wrapper && wrapper.classList.contains('is-adding')) {
            setupAddMode();
        } else if (wrapper && wrapper.classList.contains('is-editing')) {
            updateMoonData({ keepExisting: true });
        }

        if(wrapper && wrapper.querySelector('.view-mode .detail-header')){
            showDetailTab('summary');
        }

        setUnsavedMarker(false);
        setSidebarEditingRow(!!startInEditMode);
        refreshSessionFormWidgets();
    }

    // --- Initialization ---
    document.addEventListener('DOMContentLoaded', function() {
        attachClickDelegation();
        attachPlanFilterDelegation();
        attachFormListeners();
        attachInputListeners();
        attachFormTabListeners();
        attachSessionFormWidgetListeners();
        attachUnsavedChangesListeners();
        initializeFormState();
    });

    // ============================================
    // THEME INTEGRATION
    // ============================================

    /**
     * Update journal chart with theme-aware colors
     * Updates grid colors, axis colors, and re-renders chart
     */
    function updateJournalChartForTheme() {
        if (!window.journalChart) return;

        const isDark = window.stylingUtils && window.stylingUtils.isDarkTheme
            ? window.stylingUtils.isDarkTheme()
            : false;

        // Theme-aware colors
        const gridColor = isDark ? 'rgba(150, 150, 150, 0.3)' : 'rgba(128, 128, 128, 0.5)';
        const textColor = isDark ? '#e0e0e0' : '#333';
        const tickColor = isDark ? '#b0b0b0' : '#666';

        // Update chart options with new colors
        if (window.journalChart.options.scales) {
            window.journalChart.options.scales.x.grid.color = gridColor;
            window.journalChart.options.scales.y.grid.color = gridColor;

            // Update tick colors
            if (window.journalChart.options.scales.x.ticks) {
                window.journalChart.options.scales.x.ticks.color = tickColor;
            }
            if (window.journalChart.options.scales.y.ticks) {
                window.journalChart.options.scales.y.ticks.color = tickColor;
            }

            // Update title colors
            if (window.journalChart.options.scales.x.title) {
                window.journalChart.options.scales.x.title.color = textColor;
            }
            if (window.journalChart.options.scales.y.title) {
                window.journalChart.options.scales.y.title.color = textColor;
            }
        }

        // Update dataset colors
        if (window.journalChart.data.datasets) {
            // Object altitude
            window.journalChart.data.datasets[0].borderColor = window.stylingUtils && window.stylingUtils.getChartLineColor
                ? window.stylingUtils.getChartLineColor(0)
                : '#36A2EB';

            // Moon altitude
            window.journalChart.data.datasets[1].borderColor = window.stylingUtils && window.stylingUtils.getColor
                ? window.stylingUtils.getColor('--warning-color', '#FFC107')
                : '#FFC107';

            // Horizon
            window.journalChart.data.datasets[2].borderColor = window.stylingUtils && window.stylingUtils.getColor
                ? window.stylingUtils.getColor('--text-primary', '#333')
                : '#333';
        }

        // Update chart with new options
        window.journalChart.update('none');
    }

    // Register theme change callback
    if (window.stylingUtils && window.stylingUtils.onThemeChange) {
        window.stylingUtils.onThemeChange(function(event) {
            console.log('[journal_section.js] Theme changed to:', event.detail.theme);
            updateJournalChartForTheme();
        });

        // Initial update when stylingUtils is available
        // Wait a bit for chart to be initialized
        setTimeout(updateJournalChartForTheme, 100);
    }

    // ============================================
    // END THEME INTEGRATION
    // ============================================

    // Expose theme update function for external calls
    window.updateJournalChartForTheme = updateJournalChartForTheme;

})();
