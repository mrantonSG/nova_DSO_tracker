    // --- Global variables (defined in inline template script) ---
    // CURRENT_USERNAME, rigsData, rigsDataLoaded, rigSort, rigTelescopeFilter are defined in the inline script

    // --- DEBUG ---
    console.log('[CONFIG_FORM] External script loaded!');
    console.log('[CONFIG_FORM] window.NOVA_CONFIG_FORM:', typeof window.NOVA_CONFIG_FORM);

    // --- Rigs Tab Functions ---

    function populateComponentFormForEdit(type, id) {
        let componentListKey;
        if (type === 'telescope') componentListKey = 'telescopes';
        else if (type === 'camera') componentListKey = 'cameras';
        else if (type === 'reducer_extender') componentListKey = 'reducers_extenders';
        else return console.error("Unknown component type:", type);

        const component = rigsData.components[componentListKey].find(c => c.id == id);
        if (!component) return console.error("Could not find component with ID:", id);

        const formType = type === 'reducer_extender' ? 'reducer' : type;
        const form = document.getElementById(`form-${formType}`);
        form.action = window.NOVA_CONFIG_FORM.urls.updateComponent;
        form.querySelector('input[name="component_id"]').value = component.id;
        form.querySelector('input[name="name"]').value = component.name;

        if (type === 'telescope') {
            form.querySelector('input[name="aperture_mm"]').value = component.aperture_mm;
            form.querySelector('input[name="focal_length_mm"]').value = component.focal_length_mm;
        } else if (type === 'camera') {
            form.querySelector('input[name="sensor_width_mm"]').value = component.sensor_width_mm;
            form.querySelector('input[name="sensor_height_mm"]').value = component.sensor_height_mm;
            form.querySelector('input[name="pixel_size_um"]').value = component.pixel_size_um;
        } else if (type === 'reducer_extender') {
            form.querySelector('input[name="factor"]').value = component.factor;
        }

        // --- START: New Share Logic ---
        const shareCheckbox = form.querySelector('input[name="is_shared"]');
        if (shareCheckbox) {
            shareCheckbox.checked = component.is_shared || false;
            // Disable sharing if it's an imported item
            if (component.original_user_id) {
                shareCheckbox.disabled = true;
                shareCheckbox.checked = false; // Can't re-share an imported item
            } else {
                shareCheckbox.disabled = false;
            }
        }
        // --- END: New Share Logic ---

        form.querySelector('button[type="submit"]').textContent = 'Update Component';
        form.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }

    function populateRigFormForEdit(id) {
        console.log('[CONFIG_FORM] populateRigFormForEdit called with id:', id, typeof id);
        console.log('[CONFIG_FORM] rigsData:', typeof rigsData, rigsData);

        const rig = rigsData.rigs.find(r => r.rig_id == id);  // Use == instead of === for type coercion
        console.log('[CONFIG_FORM] Found rig:', rig);
        if (!rig) {
            console.error('[CONFIG_FORM] Rig not found!');
            return;
        }

        const form = document.getElementById('form-rig');
        console.log('[CONFIG_FORM] Form found:', form);
        form.querySelector('input[name="rig_id"]').value = rig.rig_id;
        form.querySelector('input[name="rig_name"]').value = rig.rig_name;
        const activeCheckbox = form.querySelector('input[name="rig_active"]');
        if (activeCheckbox) {
            activeCheckbox.checked = rig.active !== false;
        }
        form.querySelector('select[name="telescope_id"]').value = rig.telescope_id;
        form.querySelector('select[name="camera_id"]').value = rig.camera_id;
        form.querySelector('select[name="reducer_extender_id"]').value = rig.reducer_extender_id || '';
        // Guide optics FK fields and OAG checkbox
        form.querySelector('select[name="guide_telescope_id"]').value = rig.guide_telescope_id || '';
        form.querySelector('select[name="guide_camera_id"]').value = rig.guide_camera_id || '';
        const oagCheckbox = form.querySelector('input[name="guide_is_oag"]');
        if (oagCheckbox) {
            oagCheckbox.checked = rig.guide_is_oag || false;
        }
        // Update guide scope row visibility based on OAG
        updateOagVisibility();
        form.querySelector('button[type="submit"]').textContent = 'Update Rig';
        form.scrollIntoView({ behavior: 'smooth', block: 'start' });
        console.log('[CONFIG_FORM] Form populated successfully');
    }

    // OAG toggle handler
    function updateOagVisibility() {
        const isOag = document.getElementById('guide_is_oag');
        const guideScopeRow = document.getElementById('guide-scope-row');
        if (isOag && guideScopeRow) {
            guideScopeRow.style.display = isOag.checked ? 'none' : '';
        }
    }

    // Attach OAG checkbox listener
    document.addEventListener('DOMContentLoaded', function() {
        const oagCheckbox = document.getElementById('guide_is_oag');
        if (oagCheckbox) {
            oagCheckbox.addEventListener('change', updateOagVisibility);
        }
    });

    function escapeHtmlAttr(str) {
        if (!str) return '';
        return String(str).replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
    }

    function safeNum(v, fallback = null) {
        const n = Number(v);
        return Number.isFinite(n) ? n : fallback;
    }

    function compareBy(a, b, getter, dir = 'asc') {
        const av = getter(a), bv = getter(b);
        const aNull = (av === null || av === undefined);
        const bNull = (bv === null || bv === undefined);
        if (aNull && bNull) return 0;
        if (aNull) return 1;
        if (bNull) return -1;
        if (av < bv) return dir === 'asc' ? -1 : 1;
        if (av > bv) return dir === 'asc' ? 1 : -1;
        return 0;
    }

    function sortRigs(rigs, sortValue) {
        const [key, dir] = sortValue.split('-');
        const getterMap = {
            name: (r) => (r.rig_name || '').toLowerCase(),
            fl:   (r) => safeNum(r.effective_focal_length, null),
            fr:   (r) => safeNum(r.f_ratio, null),
            scale:(r) => safeNum(r.image_scale, null),
            fovw: (r) => safeNum(r.fov_w_arcmin, null),
            recent: (r) => {
                const ts = r.created_at || r.updated_at || '';
                const tnum = Date.parse(ts);
                return Number.isFinite(tnum) ? tnum : (r.rig_id || '').toString();
            }
        };
        const getter = getterMap[key] || getterMap.name;
        const rigsCopy = rigs.slice();
        rigsCopy.sort((a, b) => compareBy(a, b, getter, dir));
        return rigsCopy;
    }

    function fetchRigsData() {
        if (rigsDataLoaded) return;
        fetch('/get_rig_data')
            .then(response => response.json())
            .then(data => {
                rigsData = data;
                if (data.sort_preference && typeof data.sort_preference === 'string') {
                    rigSort = data.sort_preference;
                    localStorage.setItem('rigSort', rigSort);
                    const sortSelectEl = document.getElementById('rig-sort');
                    if (sortSelectEl) sortSelectEl.value = rigSort;
                }
                renderRigsUI();
                updateSamplingInfo();
                rigsDataLoaded = true;
            })
            .catch(error => console.error("Error fetching rigs data:", error));
    }

    function renderRigsUI() {
        console.log('[CONFIG_FORM] renderRigsUI called!');
        const data = rigsData;
        console.log('[CONFIG_FORM] rigsData structure:', typeof data, data);

        // Validate data structure
        if (!data || typeof data !== 'object') {
            console.error('[CONFIG_FORM] Invalid rigsData:', data);
            return;
        }
        if (!data.components || !Array.isArray(data.components.telescopes)) {
            console.error('[CONFIG_FORM] Invalid data.components:', data.components);
            return;
        }
        if (!data.rigs || !Array.isArray(data.rigs)) {
            console.error('[CONFIG_FORM] Invalid data.rigs:', data.rigs);
            return;
        }

        const { telescopes, cameras, reducers_extenders } = data.components;
        const { rigs } = data;

        // --- Telescope filter: rebuild the dropdown options from the loaded rigs ---
        // Distinct telescope names, alphabetical. Rigs whose telescope did not resolve
        // (no telescope_name) are only shown under "All telescopes".
        const distinctTelescopes = [...new Set(
            rigs.map(r => r.telescope_name).filter(name => name)
        )].sort((a, b) => a.localeCompare(b, undefined, { sensitivity: 'base' }));
        if (rigTelescopeFilter && !distinctTelescopes.includes(rigTelescopeFilter)) {
            // Stored telescope no longer exists → fall back to "All telescopes", clear the key
            rigTelescopeFilter = '';
            localStorage.removeItem('rigTelescopeFilter');
        }
        const telescopeFilterEl = document.getElementById('rig-telescope-filter');
        if (telescopeFilterEl) {
            telescopeFilterEl.innerHTML = '<option value="">' + window.t('all_telescopes') + '</option>' +
                distinctTelescopes.map(name => `<option value="${escapeHtmlAttr(name)}">${window.escapeHtml(name)}</option>`).join('');
            telescopeFilterEl.value = rigTelescopeFilter;
        }
        const filteredRigs = rigTelescopeFilter
            ? rigs.filter(r => r.telescope_name === rigTelescopeFilter)
            : rigs;

        const sortSelectEl = document.getElementById('rig-sort');
        const currentSort = sortSelectEl ? (sortSelectEl.value || rigSort) : rigSort;
        if (sortSelectEl && sortSelectEl.value !== currentSort) {
            sortSelectEl.value = currentSort;
        }
        const rigsSorted = sortRigs(filteredRigs, currentSort);

        // --- Helper to create shared/imported indicator ---
        const createIndicator = (c) => {
            if (c.original_user_id) return ' <span class="shared-indicator" title="Imported item">Imported</span>';
            if (c.is_shared) return ' <span class="shared-indicator" title="You are sharing this item">Shared</span>';
            return '';
        };

        document.getElementById('telescope-list').innerHTML = telescopes.map(t => `
            <li>
                <div class="item-info">${window.escapeHtml(t.name)} (${t.aperture_mm}mm / ${t.focal_length_mm}mm)${createIndicator(t)}</div>
                <div class="item-actions">
                    <button type="button" class="edit-btn" onclick="populateComponentFormForEdit('telescope', '${t.id}')">${window.t('edit')}</button>
                    <form action="${window.NOVA_CONFIG_FORM.urls.deleteComponent}" method="post" data-confirm="Deleting a component is permanent and cannot be undone. Are you sure?">
                        <input type="hidden" name="component_id" value="${t.id}"><input type="hidden" name="component_type" value="telescopes">
                        <button type="submit" class="delete-btn">${window.t('delete')}</button>
                    </form>
                </div>
            </li>`).join('') || '<li>No telescopes defined.</li>';

        document.getElementById('camera-list').innerHTML = cameras.map(c => `
            <li>
                <div class="item-info">${window.escapeHtml(c.name)} (${c.pixel_size_um}μm pixel)${createIndicator(c)}</div>
                <div class="item-actions">
                    <button type="button" class="edit-btn" onclick="populateComponentFormForEdit('camera', '${c.id}')">${window.t('edit')}</button>
                    <form action="${window.NOVA_CONFIG_FORM.urls.deleteComponent}" method="post" data-confirm="Deleting a component is permanent and cannot be undone. Are you sure?">
                        <input type="hidden" name="component_id" value="${c.id}"><input type="hidden" name="component_type" value="cameras">
                        <button type="submit" class="delete-btn">${window.t('delete')}</button>
                    </form>
                </div>
            </li>`).join('') || `<li>${window.t('no_cameras_defined')}</li>`;

        document.getElementById('reducer-list').innerHTML = reducers_extenders.map(r => `
            <li>
                <div class="item-info">${window.escapeHtml(r.name)} (${r.factor}x)${createIndicator(r)}</div>
                <div class="item-actions">
                    <button type="button" class="edit-btn" onclick="populateComponentFormForEdit('reducer_extender', '${r.id}')">${window.t('edit')}</button>
                    <form action="${window.NOVA_CONFIG_FORM.urls.deleteComponent}" method="post" data-confirm="Deleting a component is permanent and cannot be undone. Are you sure?">
                        <input type="hidden" name="component_id" value="${r.id}"><input type="hidden" name="component_type" value="reducers_extenders">
                        <button type="submit" class="delete-btn">${window.t('delete')}</button>
                    </form>
                </div>
            </li>`).join('') || `<li>${window.t('no_reducers_defined')}</li>`;

        const teleSelect = document.getElementById('tele_select');
        const camSelect = document.getElementById('cam_select');
        const redSelect = document.getElementById('red_select');
        const guideTeleSelect = document.getElementById('guide_telescope_id');
        const guideCamSelect = document.getElementById('guide_camera_id');

        if(teleSelect) teleSelect.innerHTML = '<option value="" disabled selected>' + window.t('select_telescope') + '</option>' + telescopes.map(t => `<option value="${t.id}">${window.escapeHtml(t.name)}</option>`).join('');
        if(camSelect) camSelect.innerHTML = '<option value="" disabled selected>' + window.t('select_camera') + '</option>' + cameras.map(c => `<option value="${c.id}">${window.escapeHtml(c.name)}</option>`).join('');
        if(redSelect) redSelect.innerHTML = '<option value="">' + window.t('none') + '</option>' + reducers_extenders.map(r => `<option value="${r.id}">${window.escapeHtml(r.name)} (${window.escapeHtml(r.factor)}x)</option>`).join('');
        // Guide optics dropdowns (same telescopes/cameras lists)
        if(guideTeleSelect) guideTeleSelect.innerHTML = '<option value="">' + window.t('none') + '</option>' + telescopes.map(t => `<option value="${t.id}">${window.escapeHtml(t.name)}</option>`).join('');
        if(guideCamSelect) guideCamSelect.innerHTML = '<option value="">' + window.t('none') + '</option>' + cameras.map(c => `<option value="${c.id}">${window.escapeHtml(c.name)}</option>`).join('');

        const rigList = document.getElementById('existing-rigs-list');
        rigList.innerHTML = rigsSorted.map(rig => {
            const tele = telescopes.find(t => t.id === rig.telescope_id);
            const cam = cameras.find(c => c.id === rig.camera_id);
            const red = reducers_extenders.find(r => r.id === rig.reducer_extender_id);

            // Build spec lines: Telescope, Camera, Reducer, Guiding (if configured)
            let specLines = [];
            specLines.push(`${window.t('telescope')}: ${tele ? window.escapeHtml(tele.name) : 'N/A'}`);
            specLines.push(`${window.t('camera')}: ${cam ? window.escapeHtml(cam.name) : 'N/A'}`);
            if (red) specLines.push(`${window.t('reducer_extender')}: ${window.escapeHtml(red.name)}`);
            // Add guiding line if guide equipment is configured
            if (rig.guide_camera_id) {
                let guidingDisplay;
                if (rig.guide_is_oag) {
                    guidingDisplay = `OAG + ${window.escapeHtml(rig.guide_camera_name || 'guide camera')}`;
                } else {
                    guidingDisplay = `${window.escapeHtml(rig.guide_telescope_name || 'guide scope')} + ${window.escapeHtml(rig.guide_camera_name || 'guide camera')}`;
                }
                specLines.push(`${window.t('guiding')}: ${guidingDisplay}`);
            }
            const specHtml = `<small>${specLines.join('<br>')}</small>`;

            // FL/scale/FOV block
            let opticsHtml = '';
            if (rig.image_scale) {
                opticsHtml = `<hr style="margin: 0.5em 0; border-color: ${(window.stylingUtils && window.stylingUtils.getColor) ? window.stylingUtils.getColor('--border-light', '#f5f5f5') : '#f5f5f5'};"><small style="color: ${(window.stylingUtils && window.stylingUtils.getColor) ? window.stylingUtils.getColor('--text-secondary', '#666') : '#666'};">${window.t('effective_fl')}: ${rig.effective_focal_length.toFixed(0)} mm (f/${rig.f_ratio.toFixed(1)})<br>${window.t('image_scale')}: ${rig.image_scale.toFixed(2)}"/px<br>${window.t('field_of_view')}: ${rig.fov_w_arcmin.toFixed(1)}' x ${rig.fov_h_arcmin.toFixed(1)}'</small>`;
            }

            // Dither data attributes for sampling line
            let ditherDataAttrs = '';
            if (rig.dither_recommendation) {
                const d = rig.dither_recommendation;
                ditherDataAttrs = `data-dither-px="${d.recommended_pixels}" data-dither-main="${d.main_scale_arcsec_px}" data-dither-guide="${d.guide_scale_arcsec_px}" data-dither-ratio="${d.ratio}"`;
            }

            // Inactive rigs stay listed: muted name plus a small "Inactive" tag
            const isActive = rig.active !== false;
            const safeName = window.escapeHtml(rig.rig_name);
            const nameHtml = isActive
                ? `<strong>${safeName}</strong>`
                : `<strong class="rig-name-inactive">${safeName}</strong><span class="rig-inactive-tag">${window.t('rig_inactive')}</span>`;

            // A rig a session refers to is not deletable: no data-confirm, so the form
            // submits and the server answers with the blocked flash.
            const deleteConfirm = rig.session_count > 0
                ? ''
                : window.t(
                    rig.framing_count > 0 ? 'rig_delete_confirm_framings' : 'rig_delete_confirm',
                    { name: rig.rig_name, framings: rig.framing_count }
                );
            const deleteConfirmAttr = deleteConfirm
                ? ` data-confirm="${escapeHtmlAttr(deleteConfirm)}"`
                : '';

            return `<li data-rig-id="${rig.rig_id}" ${ditherDataAttrs} style="display:block;">
                        <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:10px;">
                            ${nameHtml}
                            <div style="display:flex; gap:6px; flex-shrink:0;">
                                <button type="button" class="edit-btn" onclick="populateRigFormForEdit('${rig.rig_id}')">${window.t('edit')}</button>
                                <form action="${window.NOVA_CONFIG_FORM.urls.deleteRig}" method="post"${deleteConfirmAttr} style="display:inline;">
                                    <input type="hidden" name="rig_id" value="${rig.rig_id}">
                                    <button type="submit" class="delete-btn">${window.t('delete')}</button>
                                </form>
                            </div>
                        </div>
                        <div class="rig-specs">${specHtml}</div>
                        <div class="rig-computed">${opticsHtml}</div>
                    </li>`;
        console.log('[CONFIG_FORM] Generated Edit button for rig:', rig.rig_name, 'id:', rig.rig_id);
        }).join('') || `<li>${window.t('no_rigs_configured')}</li>`;

        document.getElementById('tele-count').innerText = telescopes.length;
        document.getElementById('cam-count').innerText = cameras.length;
        document.getElementById('red-count').innerText = reducers_extenders.length;
        document.getElementById('rig-count').innerText = rigTelescopeFilter
            ? window.t('rig_count_of', { shown: filteredRigs.length, total: rigs.length })
            : String(rigs.length);
    }

    function updateSamplingInfo() {
        const seeingSelect = document.getElementById('seeing-select');
        const selectedSeeing = seeingSelect.value;
        const rigListItems = document.querySelectorAll('#existing-rigs-list li');

        rigListItems.forEach(item => {
            const infoContainer = item.querySelector('.rig-computed');
            infoContainer.querySelectorAll('.rig-dither-line, .rig-sampling-line, .sampling-binning-tip').forEach(el => el.remove());

            const rigId = item.dataset.rigId;
            const rigIdNum = parseInt(rigId, 10);
            const rig = rigsData.rigs.find(r => r.rig_id === rigIdNum);

            // Dither line — shown if guide equipment configured (independent of sampling)
            const ditherPx = item.dataset.ditherPx;
            if (ditherPx) {
                const ditherMain = item.dataset.ditherMain;
                const ditherGuide = item.dataset.ditherGuide;
                const ditherRatio = item.dataset.ditherRatio;
                const tooltip = `Main: ${ditherMain}"/px · Guide: ${ditherGuide}"/px · Ratio: ${ditherRatio}×`;
                const ditherEl = document.createElement('div');
                ditherEl.className = 'rig-dither-line';
                let ditherHtml = `Guide-cam dither: <strong title="${tooltip}">${ditherPx} px</strong>`;
                if (parseInt(ditherPx) > 9) {
                    ditherHtml += `<span class="rig-dither-cap-warning"> — check your software's max</span>`;
                }
                ditherEl.innerHTML = ditherHtml;
                infoContainer.appendChild(ditherEl);
            }

            // Sampling line — shown only when seeing condition selected
            if (selectedSeeing === 'none') return;
            if (rig && rig.image_scale) {
                const imageScale = rig.image_scale;
                const [seeingLow, seeingHigh] = selectedSeeing.split('-').map(parseFloat);
                const seeingAvg = (seeingLow + seeingHigh) / 2;
                const samplingAvg = seeingAvg / imageScale;

                let text = '', colorClass = '', isOversampled = false;
                if (samplingAvg > 4.0) { text = `${window.t('oversampled')}: ${samplingAvg.toFixed(1)} px/FWHM`; colorClass = 'sampling-oversampled'; isOversampled = true; }
                else if (samplingAvg > 3.0) { text = `${window.t('slightly_oversampled')}: ${samplingAvg.toFixed(1)} px/FWHM`; colorClass = 'sampling-slightly-oversampled'; isOversampled = true; }
                else if (samplingAvg >= 1.0) { text = `${window.t('good_sampling')}: ${samplingAvg.toFixed(1)} px/FWHM`; colorClass = 'sampling-good'; }
                else if (samplingAvg >= 0.67) { text = `${window.t('slightly_undersampled')}: ${samplingAvg.toFixed(1)} px/FWHM`; colorClass = 'sampling-slightly-undersampled'; }
                else { text = `${window.t('undersampled')}: ${samplingAvg.toFixed(1)} px/FWHM`; colorClass = 'sampling-undersampled'; }

                const samplingEl = document.createElement('div');
                samplingEl.className = `rig-sampling-line ${colorClass}`;
                samplingEl.innerHTML = `${text.split(':')[0]}: <strong>${text.split(':')[1]}</strong>`;
                infoContainer.appendChild(samplingEl);

                if (isOversampled) {
                    const binningEl = document.createElement('small');
                    binningEl.className = 'sampling-binning-tip';
                    const binnedScale = (imageScale * 2).toFixed(2);
                    const binnedSampling = (samplingAvg / 2).toFixed(1);
                    binningEl.textContent = `Tip: 2x2 binning would yield ~${binnedScale}"/px (${binnedSampling} px/FWHM)`;
                    infoContainer.appendChild(binningEl);
                }
            }
        });
    }
    function fetchSharedItems() {
        fetch('/api/get_shared_items')
            .then(response => response.json())
            .then(data => {
                const objectsBody = document.getElementById('shared-objects-body');
                const componentsBody = document.getElementById('shared-components-body');
                const viewsBody = document.getElementById('shared-views-body');

                const importedObjectIds = new Set(data.imported_object_ids || []);
                const importedComponentIds = new Set(data.imported_component_ids || []);
                const importedViewIds = new Set(data.imported_view_ids || []);

                // --- Render Shared Objects ---
                if (data.objects && data.objects.length > 0) {
                    objectsBody.innerHTML = data.objects.map(obj => {
                        const isImported = importedObjectIds.has(obj.id);
                        const isOwner = (obj.shared_by_user === CURRENT_USERNAME);
                        const status = isImported ? 'imported' : 'unimported';

                        let actionButton = '';
                        if (isOwner) {
                            actionButton = `<button class="owner-button" disabled>Owner</button>`;
                        } else if (isImported) {
                            actionButton = `<button class="imported-button" disabled>Imported</button>`;
                        } else {
                            actionButton = `<button class="action-button import-button" onclick="importSharedItem(${obj.id}, 'object', this)">Import</button>`;
                        }

                        const dataAttrs = `
                            data-id="${window.escapeHtml(obj.id)}"
                            data-status="${status}"
                            data-object_name="${window.escapeHtml(obj.object_name)}"
                            data-common_name="${window.escapeHtml(obj.common_name)}"
                            data-type="${window.escapeHtml(obj.type || '')}"
                            data-constellation="${window.escapeHtml(obj.constellation || '')}"
                            data-shared_by_user="${window.escapeHtml(obj.shared_by_user)}"
                        `;

                        const imgHtml = obj.image_url
                            ? `<img src="${window.escapeHtml(obj.image_url)}" style="width: 34px; height: 34px; object-fit: cover; border-radius: 3px; vertical-align: middle; border: 1px solid ${(window.stylingUtils && window.stylingUtils.getColor) ? window.stylingUtils.getColor('--border-medium', '#ddd') : '#ddd'};" title="Has image">`
                            : '';

                        return `
                        <tr ${dataAttrs}>
                            <td style="text-align: center; padding: 4px;">${imgHtml}</td>
                            <td><strong>${window.escapeHtml(obj.object_name)}</strong></td>
                            <td>${window.escapeHtml(obj.common_name)}</td>
                            <td>${window.escapeHtml(obj.type || 'N/A')}</td>
                            <td>${window.escapeHtml(obj.constellation || 'N/A')}</td>
                            <td>${window.escapeHtml(obj.shared_by_user)}</td>
                            <td class="notes-cell">
                                <button class="action-button notes-button"
                                        data-action="show-shared-notes"
                                        data-object-name="${window.escapeHtml(obj.object_name)}"
                                        data-notes="${window.escapeHtml(obj.shared_notes || '')}">
                                    View
                                </button>
                            </td>
                            <td class="action-cell">${actionButton}</td>
                        </tr>`;
                    }).join('');
                    // Failed thumbnail → same placeholder icon as Config → Objects
                    const placeholderTpl = document.getElementById('image-placeholder-icon-tpl');
                    objectsBody.querySelectorAll('img').forEach(img => {
                        img.addEventListener('error', () => {
                            const ph = document.createElement('span');
                            ph.className = 'obj-thumb-placeholder obj-thumb-placeholder-sm';
                            if (placeholderTpl) ph.appendChild(placeholderTpl.content.cloneNode(true));
                            img.replaceWith(ph);
                        }, { once: true });
                    });
                } else {
                    objectsBody.innerHTML = '<tr><td colspan="8" style="text-align: center; padding: 20px; color: ' + ((window.stylingUtils && window.stylingUtils.getColor) ? window.stylingUtils.getColor('--text-secondary', '#555') : '#555') + ';">No shared objects found from other users.</td></tr>';
                }

                // --- Render Shared Components ---
                if (data.components && data.components.length > 0) {
                    componentsBody.innerHTML = data.components.map(comp => {
                        const isImported = importedComponentIds.has(comp.id);
                        const isOwner = (comp.shared_by_user === CURRENT_USERNAME);
                        const status = isImported ? 'imported' : 'unimported';

                        let actionButton = '';
                        if (isOwner) {
                            actionButton = `<button class="owner-button" disabled>Owner</button>`;
                        } else if (isImported) {
                            actionButton = `<button class="imported-button" disabled>Imported</button>`;
                        } else {
                            actionButton = `<button class="action-button import-button" onclick="importSharedItem(${comp.id}, 'component', this)">Import</button>`;
                        }

                        const dataAttrs = `
                            data-id="${window.escapeHtml(comp.id)}"
                            data-status="${status}"
                            data-name="${window.escapeHtml(comp.name)}"
                            data-kind="${window.escapeHtml(comp.kind)}"
                            data-shared_by_user="${window.escapeHtml(comp.shared_by_user)}"
                        `;

                        return `
                        <tr ${dataAttrs}>
                            <td><strong>${window.escapeHtml(comp.name)}</strong></td>
                            <td>${window.escapeHtml(comp.kind)}</td>
                            <td>${window.escapeHtml(comp.shared_by_user)}</td>
                            <td class="action-cell">${actionButton}</td>
                        </tr>`;
                    }).join('');
                } else {
                    componentsBody.innerHTML = '<tr><td colspan="4" style="text-align: center; padding: 20px; color: ' + ((window.stylingUtils && window.stylingUtils.getColor) ? window.stylingUtils.getColor('--text-secondary', '#555') : '#555') + ';">No shared components found from other users.</td></tr>';
                }

                // --- Render Shared Views ---
                if (data.views && data.views.length > 0) {
                    viewsBody.innerHTML = data.views.map(view => {
                        const isImported = importedViewIds.has(view.id);
                        const isOwner = (view.shared_by_user === CURRENT_USERNAME);
                        const status = isImported ? 'imported' : 'unimported';

                        let actionButton = '';
                        if (isOwner) {
                            actionButton = `<button class="owner-button" disabled>Owner</button>`;
                        } else if (isImported) {
                            actionButton = `<button class="imported-button" disabled>Imported</button>`;
                        } else {
                            actionButton = `<button class="action-button import-button" onclick="importSharedItem(${view.id}, 'view', this)">Import</button>`;
                        }

                        const dataAttrs = `
                            data-id="${window.escapeHtml(view.id)}"
                            data-status="${status}"
                            data-name="${window.escapeHtml(view.name)}"
                            data-description="${window.escapeHtml(view.description || '')}"
                            data-shared_by_user="${window.escapeHtml(view.shared_by_user)}"
                        `;

                        return `
                        <tr ${dataAttrs}>
                            <td><strong>${window.escapeHtml(view.name)}</strong></td>
                            <td>${window.escapeHtml(view.description || '-')}</td>
                            <td>${window.escapeHtml(view.shared_by_user)}</td>
                            <td class="action-cell">${actionButton}</td>
                        </tr>`;
                    }).join('');
                } else {
                    viewsBody.innerHTML = '<tr><td colspan="4" style="text-align: center; padding: 20px; color: ' + ((window.stylingUtils && window.stylingUtils.getColor) ? window.stylingUtils.getColor('--text-secondary', '#555') : '#555') + ';">No shared views found from other users.</td></tr>';
                }
            })
            .catch(error => {
                console.error("Error fetching shared items:", error);
                document.getElementById('shared-objects-body').innerHTML = '<tr><td colspan="8" style="text-align: center; color: ' + ((window.stylingUtils && window.stylingUtils.getDangerColor) ? window.stylingUtils.getDangerColor() : 'red') + ';">' + window.t('error_loading_shared') + '</td></tr>';
                document.getElementById('shared-components-body').innerHTML = '<tr><td colspan="4" style="text-align: center; color: ' + ((window.stylingUtils && window.stylingUtils.getDangerColor) ? window.stylingUtils.getDangerColor() : 'red') + ';">' + window.t('error_loading_shared') + '</td></tr>';
                document.getElementById('shared-views-body').innerHTML = '<tr><td colspan="4" style="text-align: center; color: ' + ((window.stylingUtils && window.stylingUtils.getDangerColor) ? window.stylingUtils.getDangerColor() : 'red') + ';">' + window.t('error_loading_shared') + '</td></tr>';
            });
    }

    async function importSharedItem(itemId, itemType, button) {
        if (!(await novaConfirm(`Are you sure you want to import this ${itemType}?`))) {
            return;
        }

        button.disabled = true;
        button.textContent = window.t('importing');

        fetch('/api/import_item', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ id: itemId, type: itemType })
        })
        .then(response => response.json())
        .then(async data => {
            if (data.status === 'success') {
                await novaAlert(data.message);
                button.textContent = window.t('imported');
                button.className = 'imported-button'; // Change class

                // Update the row's status for filtering
                const row = button.closest('tr');
                if(row) row.dataset.status = 'imported';
            } else {
                await novaAlert(`${window.t('error')}: ${data.message}`);
                button.disabled = false;
                button.textContent = window.t('import_btn');
            }
        })
        .catch(async error => {
            console.error('Import failed:', error);
            await novaAlert('Import failed. See console for details.');
            button.disabled = false;
            button.textContent = 'Import';
        });
    }

    function showSharedNotes(objectName, notesHtml) {
        document.getElementById('notes-modal-title').textContent = `${window.t('shared_notes_for')} ${objectName}`;
        document.getElementById('notes-modal-content').innerHTML = notesHtml; // Notes are pre-sanitized by the backend
        document.getElementById('notes-modal').classList.add('is-visible');
    }

    function closeNotesModal() {
        document.getElementById('notes-modal').classList.remove('is-visible');
    }

    function filterSharedTables() {
        ['objects', 'components', 'views'].forEach(type => {
            const tableId = `shared-${type}-table`;
            const bodyId = `shared-${type}-body`;
            const table = document.getElementById(tableId);
            const body = document.getElementById(bodyId);
            if (!table || !body) return;

            // 1. Get all filter values from the header
            const filters = {};
            table.querySelectorAll('.filter-row [data-col]').forEach(input => {
                filters[input.dataset.col] = input.value.toLowerCase();
            });

            // 2. Loop through all data rows in the body
            body.querySelectorAll('tr[data-id]').forEach(row => {
                let show = true;

                // Check each filter against the row's data
                for (const col in filters) {
                    const filterVal = filters[col];
                    if (filterVal === 'all') continue; // Skip 'all' dropdowns

                    const rowVal = (row.dataset[col] || '').toLowerCase();

                    if (col === 'status') {
                        if (filterVal === 'imported' && rowVal !== 'imported') show = false;
                        if (filterVal === 'unimported' && rowVal !== 'unimported') show = false;
                    } else {
                        if (!rowVal.includes(filterVal)) {
                            show = false;
                        }
                    }
                    if (!show) break; // Stop checking if one filter fails
                }

                row.style.display = show ? '' : 'none';
            });
        });
    }

    // Turns the fetch-details result (final SSE event or bulk JSON) into
    // translated lines. Also used by objects_section.js for the bulk message.
    window.novaFetchDetailsReport = function(data) {
        const s = data.summary || {};
        const counts = [
            ['fetch_sum_filled', s.filled],
            ['fetch_sum_nothing_missing', s.nothing_missing],
            ['fetch_sum_no_new_data', s.no_new_data],
            ['fetch_sum_mismatch', s.mismatch],
            ['fetch_sum_not_found', s.not_found],
            ['fetch_sum_no_position', s.no_position],
            // The object that hit the outage got nothing from SIMBAD either.
            ['fetch_sum_not_checked', (s.not_checked || 0) + (s.simbad_unavailable || 0)],
            ['fetch_sum_errors', s.errors],
        ];
        const summary = counts
            .filter(([, n]) => n > 0)
            .map(([key, n]) => window.t(key, { count: n }));
        const mismatches = (data.mismatches || []).map(m => (
            m.distance_arcmin === null || m.distance_arcmin === undefined
                ? window.t('fetch_mismatch_row_no_position', { id: m.object, main_id: m.main_id || '?' })
                : window.t('fetch_mismatch_row', {
                    id: m.object, main_id: m.main_id || '?',
                    distance: m.distance_arcmin, tolerance: m.tolerance_arcmin,
                })
        ));
        return {
            summary: summary,
            stopped: !!data.simbad_unavailable,
            mismatches: mismatches,
            notFound: data.not_found || [],
        };
    };

    function fillFetchList(listId, blockId, lines) {
        const list = document.getElementById(listId);
        const block = blockId ? document.getElementById(blockId) : null;
        if (!list) return;
        list.replaceChildren(...lines.map(line => {
            const li = document.createElement('li');
            li.textContent = line;
            return li;
        }));
        if (block) block.hidden = lines.length === 0;
    }

    function showFetchResults(data) {
        const content = document.getElementById('fetch-progress-content');
        const results = document.getElementById('fetch-progress-results');
        const title = document.getElementById('fetch-progress-title');
        const bar = document.getElementById('fetch-progress-bar');
        if (!results) { window.location.reload(); return; }
        const report = window.novaFetchDetailsReport(data);

        if (title) title.textContent = window.t('fetch_done');
        if (bar) { bar.classList.remove('active'); bar.style.removeProperty('animation'); }
        if (content) content.classList.add('has-results');

        fillFetchList('fetch-results-summary', null, report.summary);
        const stopped = document.getElementById('fetch-results-stopped');
        if (stopped) {
            stopped.textContent = window.t('fetch_simbad_stopped');
            stopped.hidden = !report.stopped;
        }
        const mmHeading = document.getElementById('fetch-results-mismatch-heading');
        if (mmHeading) mmHeading.textContent = window.t('fetch_mismatch_heading');
        fillFetchList('fetch-results-mismatches', 'fetch-results-mismatch-block', report.mismatches);
        const nfHeading = document.getElementById('fetch-results-notfound-heading');
        if (nfHeading) nfHeading.textContent = window.t('not_found_in_simbad');
        fillFetchList('fetch-results-notfound', 'fetch-results-notfound-block', report.notFound);

        const close = document.getElementById('fetch-results-close');
        if (close) close.addEventListener('click', () => window.location.reload(), { once: true });
        results.hidden = false;
        if (close) close.focus();
    }

    async function confirmAndFetchDetails(formElement) {
        if (!(await novaConfirm("This will scan all your objects and fetch missing details (Type, Magnitude, Size, etc.) from external databases.\n\nDepending on your library size, this may take a few moments.\n\nProceed?"))) {
            return;
        }

        const button = document.getElementById('fetch-details-button');
        const modal = document.getElementById('fetch-progress-modal');
        const bar = document.getElementById('fetch-progress-bar');
        const text = document.getElementById('fetch-progress-text');

        if (button) { button.disabled = true; button.innerText = 'Connecting...'; }
        if (modal) modal.style.display = 'flex';

        // Reset bar visual state for manual control (disable CSS animation for width)
        if (bar) {
            bar.style.width = '0%';
            bar.classList.add('active'); // Keep stripes
            bar.style.animation = 'progress-stripes 1s linear infinite'; // Only stripes, no growth
        }

        const evtSource = new EventSource(window.NOVA_CONFIG_FORM.urls.streamFetchDetails);

        evtSource.onmessage = function(e) {
            try {
                const data = JSON.parse(e.data);

                if (data.error) {
                    text.innerText = "Error: " + data.error;
                    text.style.color = "red";
                    evtSource.close();
                    if(button) { button.disabled = false; button.innerText = 'Retry'; }
                    return;
                }

                // Update UI
                if (data.progress !== undefined && bar) {
                    bar.style.width = data.progress + '%';
                }
                if (data.message && text) {
                    text.innerText = data.message;
                }

                // Completion: keep the window open with the summary; Close reloads.
                if (data.done) {
                    evtSource.close();
                    if (bar) bar.style.width = '100%';
                    showFetchResults(data);
                }
            } catch (err) {
                console.error("Stream parse error:", err);
            }
        };

        evtSource.onerror = function(err) {
            console.error("EventSource failed:", err);
            evtSource.close();
            if (text) {
                text.innerText = "Connection lost. Refreshing page...";
            }
            setTimeout(() => window.location.reload(), 2000);
        };
    }
    // --- NEW Import Handler (replaces setupImport) ---
        async function handleImportSubmit(fileInput, entityName) {
            if (!fileInput.files[0]) return; // No file selected

            let confirmMsg = `This will import the ${entityName}. Are you sure?`;
            if (entityName === 'configuration' || entityName === 'journal' || entityName === 'rigs file') {
                confirmMsg = `This will merge/overwrite your current ${entityName}. The existing data will be backed up. Are you sure?`;
            }

            if (await novaConfirm(confirmMsg)) {
                // User confirmed, submit via fetch
                const formData = new FormData();
                formData.append("file", fileInput.files[0]);
                const url = fileInput.form.action; // Get URL from the form's action attribute

                // 1. Show a "please wait" message
                const msgContainer = document.getElementById('flash-message-container');
                if (msgContainer) {
                    msgContainer.innerHTML =
                        '<div class="flash-message nova-toast nova-toast--loading">' +
                        '<span class="nova-toast-icon" aria-hidden="true">' +
                        '<svg class="nova-toast-spinner" width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M8 2.5a5.5 5.5 0 1 1-5.5 5.5"/></svg>' +
                        '</span><span class="nova-toast-text"></span>' +
                        '<span class="nova-toast-bar" aria-hidden="true"></span></div>';
                    msgContainer.querySelector('.nova-toast-text').textContent =
                        `Importing ${entityName}, please wait...`;
                }

                fetch(url, {
                    method: "POST",
                    body: formData,
                    redirect: 'manual'  // <-- CRITICAL: Do NOT follow the redirect
                })
                .then(resp => {
                    // resp.type will be 'opaqueredirect' if the server-side
                    // (Python) finished and sent a redirect(). This is SUCCESS.
                    // resp.ok will be true if the server just sent 200 OK (no redirect).
                    // resp.ok will be false if the server sent 400/500 (an error).

                    if (resp.ok || resp.type === 'opaqueredirect') {
                        // SUCCESS! The server has set the flash message.
                        // Now we reload the page to see it.
                        window.location.reload();
                    } else {
                        // This handles server errors (4xx, 5xx)
                        throw new Error(`Import failed: Server returned status ${resp.status}`);
                    }
                })
                .catch(async err => {
                    // This catches network failures or the error thrown above
                    await novaAlert(`${entityName} ${window.t('import_failed')}: ${err.message}`);
                    if (msgContainer) msgContainer.innerHTML = '';
                    fileInput.value = ""; // Clear on failure
                });

            } else {
                // User cancelled, clear the file input so they can try again
                fileInput.value = "";
            }
        }
    // --- Image Upload Logic ---
    function uploadObjectImage(fileInput, targetInputId) {
        if (!fileInput.files[0]) return;

        const formData = new FormData();
        formData.append("file", fileInput.files[0]);

        const btn = fileInput.previousElementSibling; // The upload button
        const originalText = btn.textContent;
        btn.textContent = "...";
        btn.disabled = true;

        fetch(window.NOVA_CONFIG_FORM.urls.uploadEditorImage, {
            method: "POST",
            body: formData
        })
        .then(response => response.json())
        .then(async data => {
            if (data.url) {
                document.getElementById(targetInputId).value = data.url;
                btn.textContent = "Done";
                setTimeout(() => { btn.textContent = originalText; btn.disabled = false; }, 1500);
            } else {
                await novaAlert("Upload error: " + (data.error || "Unknown error"));
                btn.textContent = originalText;
                btn.disabled = false;
            }
        })
        .catch(async err => {
            console.error("Upload failed:", err);
            await novaAlert(window.t('upload_failed'));
            btn.textContent = originalText;
            btn.disabled = false;
        });

        fileInput.value = ""; // Reset
    }

    // --- Save Logic for Objects (API) ---
    function saveObjectData(btn, objectName) {
        const originalText = btn.textContent;
        btn.textContent = "Saving...";
        btn.disabled = true;

        // Helper to safely get value by ID
        const getVal = (id) => {
            const el = document.getElementById(id);
            return el ? (el.type === 'checkbox' ? el.checked : el.value) : "";
        };

        // Gather ALL fields to prevent overwriting with nulls
        // Note: IDs match the standard naming convention (e.g. ra_M31)
        const payload = {
            object_id: objectName,
            name: getVal(`name_${objectName}`),
            ra: getVal(`ra_${objectName}`),
            dec: getVal(`dec_${objectName}`),
            constellation: getVal(`constellation_${objectName}`),
            type: getVal(`type_${objectName}`),
            magnitude: getVal(`magnitude_${objectName}`),
            size: getVal(`size_${objectName}`),
            sb: getVal(`sb_${objectName}`),
            is_active: getVal(`active_project_${objectName}`),
            project_notes: getVal(`project_${objectName}`), // Trix updates hidden input
            is_shared: getVal(`is_shared_${objectName}`),
            shared_notes: getVal(`shared_notes_${objectName}`),

            // --- NEW INSPIRATION FIELDS ---
            image_url: getVal(`image_url_${objectName}`),
            image_credit: getVal(`image_credit_${objectName}`),
            image_source_link: getVal(`image_source_link_${objectName}`), // Ensure image link is saved
            description_text: getVal(`description_text_${objectName}`),
            description_credit: getVal(`description_credit_${objectName}`), // Ensure text credit is saved
            description_source_link: getVal(`description_source_link_${objectName}`) // Ensure text link is saved
        };

        fetch('/api/update_object', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload)
        })
        .then(response => response.json())
        .then(async data => {
            if (data.status === 'success') {
                // Flash success button state
                btn.textContent = "Saved!";
                btn.style.backgroundColor = (window.stylingUtils && window.stylingUtils.getSuccessColor) ? window.stylingUtils.getSuccessColor() : "#28a745";
                setTimeout(() => {
                    btn.textContent = originalText;
                    btn.style.backgroundColor = ""; // Reset to default
                    btn.disabled = false;
                }, 2000);
            } else {
                await novaAlert("Error saving: " + data.message);
                btn.textContent = originalText;
                btn.disabled = false;
            }
        })
        .catch(async err => {
            console.error(err);
            await novaAlert(window.t('network_error_saving'));
            btn.textContent = originalText;
            btn.disabled = false;
        });
    }
    // --- Main Initializer ---
    document.addEventListener('DOMContentLoaded', () => {
        // Double-initialization guard
        if (window.novaState && window.novaState.data && window.novaState.data.configFormInitialized) {
            console.log('[CONFIG_FORM] Already initialized, skipping...');
            return;
        }

        // Mark as initialized
        if (window.novaState && window.novaState.data) {
            window.novaState.data.configFormInitialized = true;
        }

        let locationDropdownsInitialized = false; // Flag to check if dropdowns are init

        // --- NEW: Location Limit & Counter Logic ---
        const MAX_ACTIVE_LOCATIONS = 5;

        function setupCharCounters() {
            document.querySelectorAll('textarea[maxlength][data-counter-id]').forEach(textarea => {
                const counterId = textarea.dataset.counterId;
                const counterEl = document.getElementById(counterId);
                if (counterEl) {
                    const updateCounter = () => { counterEl.textContent = `${textarea.value.length} / ${textarea.maxLength}`; };
                    textarea.addEventListener('input', updateCounter);
                    updateCounter();
                }
            });
        }

        function manageActiveLocationLimit() {
            const checkboxes = document.querySelectorAll('.locations-list .active-location-checkbox');
            const checkedCount = document.querySelectorAll('.locations-list .active-location-checkbox:checked').length;
            const counterEl = document.getElementById('active-location-counter');

            if(counterEl) {
                counterEl.textContent = `(${checkedCount} / ${MAX_ACTIVE_LOCATIONS} active)`;
                if (checkedCount >= MAX_ACTIVE_LOCATIONS) {
                    counterEl.style.color = (window.stylingUtils && window.stylingUtils.getDangerColor) ? window.stylingUtils.getDangerColor() : '#dc3545';
                    counterEl.style.fontWeight = 'bold';
                } else {
                    counterEl.style.color = (window.stylingUtils && window.stylingUtils.getColor) ? window.stylingUtils.getColor('--text-secondary', '#555') : '#555';
                    counterEl.style.fontWeight = 'normal';
                }
            }

            if (checkedCount >= MAX_ACTIVE_LOCATIONS) {
                checkboxes.forEach(cb => {
                    if (!cb.checked) {
                        cb.disabled = true;
                        cb.closest('div').style.opacity = '0.5';
                    }
                });
            } else {
                checkboxes.forEach(cb => {
                    cb.disabled = false;
                    cb.closest('div').style.opacity = '1';
                });
            }
        }
        // --- END of new logic block ---

        // --- Anonymous telemetry client ping (once per 24h) ---
        try {
          const TELEMETRY_KEY = 'novaTelemetryPingAt', lastPing = parseInt(localStorage.getItem(TELEMETRY_KEY) || '0', 10), now = Date.now(), DAY_MS = 86400000;
          const telemetryEnabled = window.NOVA_CONFIG_FORM.telemetryEnabled;
          if (telemetryEnabled && (now - lastPing) > DAY_MS) {
            fetch('/telemetry/ping', { method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({ browser_user_agent: navigator.userAgent })})
              .then(() => localStorage.setItem(TELEMETRY_KEY, String(now))).catch(()=>{});
          }
        } catch (e) {}

        // --- Tab Management ---
        const tabs = document.querySelectorAll('.tab-button');
        const contentPanels = {
            general: document.getElementById('general-tab-content'),
            locations: document.getElementById('locations-tab-content'),
            objects: document.getElementById('objects-tab-content'),
            rigs: document.getElementById('rigs-tab-content'),
            shared: document.getElementById('shared-tab-content')
        };
        let activeTab = localStorage.getItem('activeConfigTab') || 'general';

        // ---
        // --- THIS IS THE CORRECTED FUNCTION TO RUN LOCATION SCRIPTS
        // ---
        function initializeLocationDropdowns() {
            // Guard: Only run this one time
            if (locationDropdownsInitialized) return;

            // This needs to run *after* the tab is visible
            setTimeout(() => {
                if (document.getElementById('locations-tab-content')) {
                    setupCharCounters();
                    manageActiveLocationLimit();
                    document.querySelectorAll('.active-location-checkbox').forEach(cb => {
                        cb.addEventListener('change', manageActiveLocationLimit);
                    });
                    locationDropdownsInitialized = true; // Mark as done
                }
            }, 0); // 0ms timeout waits for next browser tick
        }

        function updateTabDisplay() {
            Object.values(contentPanels).forEach(panel => { if(panel) panel.style.display = 'none'; });
            tabs.forEach(tab => tab.classList.toggle('active', tab.dataset.tab === activeTab));
            if (contentPanels[activeTab]) contentPanels[activeTab].style.display = 'block';

            // --- THIS IS THE KEY CHANGE ---
            // Call the init function when the tab is shown
            if (activeTab === 'locations') {
                initializeLocationDropdowns();
            }
            // --- END KEY CHANGE ---

            // Description textareas can't measure scrollHeight while their tab
            // panel is display:none, so re-run the resize once it's visible.
            if (activeTab === 'objects' && window.resizeAllObjectDescriptionTextareas) {
                window.resizeAllObjectDescriptionTextareas();
            }

            if (activeTab === 'rigs') fetchRigsData();
            if (activeTab === 'shared' && contentPanels['shared']) { fetchSharedItems(); }
            if (activeTab === 'general') initOfflineSkyStorage();
            localStorage.setItem('activeConfigTab', activeTab);
        }
        tabs.forEach(tab => tab.addEventListener('click', () => { activeTab = tab.dataset.tab; updateTabDisplay(); }));
        updateTabDisplay(); // Run on page load

        // Activate tab from URL params (e.g. from Scan Frame "Add to DB")
        const _cfgUrlP = new URLSearchParams(window.location.search);
        const _cfgTab  = _cfgUrlP.get('prefill_config_tab');
        if (_cfgTab) {
            const _tabBtn = document.querySelector(
                '.tab-button[data-tab="' + _cfgTab + '"]');
            if (_tabBtn) _tabBtn.click();
        }

        // --- NEW: Trix Editor File Upload Handler ---
        function handleTrixAttachmentAdd(event) {
            if (!event.attachment.file) { return; }
            const file = event.attachment.file;
            const formData = new FormData();
            formData.append("file", file);
            event.attachment.setUploadProgress(0);
            fetch(window.NOVA_CONFIG_FORM.urls.uploadEditorImage, {
                method: "POST",
                body: formData
            })
            .then(response => response.json())
            .then(async data => {
                if (data.url) {
                    event.attachment.setAttributes({
                        url: data.url,
                        href: data.url
                    });
                    event.attachment.setUploadProgress(100);
                } else if (data.error) {
                    console.error("Trix upload error:", data.error);
                    event.attachment.remove();
                    await novaAlert("Image upload failed: " + data.error);
                }
            })
            .catch(async error => {
                console.error("Trix upload network error:", error);
                event.attachment.remove();
                await novaAlert(window.t('image_upload_failed_network'));
            });
        }
        document.addEventListener("trix-attachment-add", handleTrixAttachmentAdd);
        // --- END: Trix Editor File Upload Handler ---

        // --- Rigs Setup ---
        const seeingSelect = document.getElementById('seeing-select');
        if (seeingSelect) seeingSelect.addEventListener('change', updateSamplingInfo);
        const rigSortEl = document.getElementById('rig-sort');
        if (rigSortEl) {
            rigSortEl.value = rigSort;
            rigSortEl.addEventListener('change', () => {
                rigSort = rigSortEl.value;
                localStorage.setItem('rigSort', rigSort);
                fetch('/set_rig_sort_preference', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ sort: rigSort }) });
                if (rigsDataLoaded) { renderRigsUI(); updateSamplingInfo(); }
            });
        }
        const rigTelescopeFilterEl = document.getElementById('rig-telescope-filter');
        if (rigTelescopeFilterEl) {
            rigTelescopeFilterEl.value = rigTelescopeFilter;
            rigTelescopeFilterEl.addEventListener('change', () => {
                rigTelescopeFilter = rigTelescopeFilterEl.value;
                if (rigTelescopeFilter) {
                    localStorage.setItem('rigTelescopeFilter', rigTelescopeFilter);
                } else {
                    localStorage.removeItem('rigTelescopeFilter');
                }
                // renderRigsUI re-applies the current sort from its own select — neither resets the other
                if (rigsDataLoaded) { renderRigsUI(); updateSamplingInfo(); }
            });
        }

        // --- Fetch Details Logic ---
        const fetchDetailsForm = document.getElementById('fetch-details-form');
        if (fetchDetailsForm) fetchDetailsForm.addEventListener('submit', function(e) { e.preventDefault(); confirmAndFetchDetails(this); });


        // --- Dropdown Menu & Import Logic ---
        document.querySelectorAll('.dropdown-btn').forEach(button => {
            button.addEventListener('click', e => {
                document.querySelectorAll('.dropdown-content.show').forEach(d => { if (d !== button.nextElementSibling) d.classList.remove('show'); });
                button.nextElementSibling.classList.toggle('show');
            });
        });

        // --- Direct event binding for file input triggers (Safari compatibility) ---
        // Safari requires file input .click() to happen in direct response to user gesture.
        // Event delegation via document loses the "user activation" context in Safari.
        document.querySelectorAll('[data-action="trigger-file-input"]').forEach(trigger => {
            trigger.addEventListener('click', function(e) {
                e.preventDefault();
                e.stopPropagation();
                const inputId = this.dataset.targetId;
                const inputEl = document.getElementById(inputId);
                if (inputEl) {
                    console.log('[CONFIG_FORM] Direct trigger file input:', inputId);
                    inputEl.click();
                } else {
                    console.error('[CONFIG_FORM] File input not found:', inputId);
                }
            }, true); // Use capture phase for maximum Safari compatibility
        });

        // --- Event delegation for click actions (excludes trigger-file-input, handled above) ---
        document.addEventListener('click', function(e) {
            const target = e.target.closest('[data-action]');
            if (!target) return;

            const action = target.dataset.action;

            // trigger-file-input is handled by direct binding above; skip here
            if (action === 'trigger-file-input') {
                return;
            }

            console.log('[CONFIG_FORM] Click action triggered:', action, target);

            switch(action) {
                case 'edit-component':
                    console.log('[CONFIG_FORM] edit-component:', target.dataset.type, target.dataset.id);
                    populateComponentFormForEdit(
                        target.dataset.type,
                        target.dataset.id
                    );
                    break;
                case 'edit-rig':
                    console.log('[CONFIG_FORM] edit-rig:', target.dataset.id);
                    populateRigFormForEdit(target.dataset.id);
                    break;
                case 'import-shared':
                    console.log('[CONFIG_FORM] import-shared:', target.dataset.id, target.dataset.itemType);
                    importSharedItem(
                        target.dataset.id,
                        target.dataset.itemType,
                        target
                    );
                    break;
                case 'view-shared':
                    console.log('[CONFIG_FORM] view-shared:', target.dataset.url);
                    if (target.dataset.url) {
                        window.location.href = target.dataset.url;
                    }
                    break;
                case 'show-shared-notes':
                    console.log('[CONFIG_FORM] show-shared-notes:', target.dataset.objectName);
                    showSharedNotes(target.dataset.objectName, target.dataset.notes);
                    break;
                case 'close-notes-modal':
                    console.log('[CONFIG_FORM] close-notes-modal');
                    closeNotesModal();
                    break;
                default:
                    console.warn('[CONFIG_FORM] Unknown action:', action);
            }

            // Handle stop propagation AFTER processing data-action (if specified on element)
            if (target.dataset.stopPropagation === 'true') {
                e.stopPropagation();
            }
        });

        // --- Event delegation for .hzn file input changes ---
        document.addEventListener('change', function(e) {
            if (e.target.classList.contains('hzn-file-input')) {
                console.log('[CONFIG_FORM] hzn-file-input change detected:', e.target);
                const textareaId = e.target.dataset.textareaId;
                if (textareaId) {
                    parseStellariumHorizon(e.target, textareaId);
                } else {
                    console.error('[CONFIG_FORM] hzn-file-input missing data-textarea-id:', e.target);
                }
            }
        });

        // Clean up event listeners when navigating away (prevents memory leaks)
        window.addEventListener('beforeunload', () => {
            document.removeEventListener("trix-attachment-add", handleTrixAttachmentAdd);
        });

        // Click outside to close dropdowns
        document.addEventListener('click', function(e) {
            const dropdownContent = e.target.closest('.dropdown-content');
            const dropdownBtn = e.target.closest('.dropdown-btn');
            if (!dropdownContent && !dropdownBtn) {
                document.querySelectorAll('.dropdown-content.show').forEach(d => d.classList.remove('show'));
            }
        });

    });

    async function parseStellariumHorizon(fileInput, textareaId) {
        const file = fileInput.files[0];
        if (!file) {
            console.warn('[CONFIG_FORM] parseStellariumHorizon: No file selected');
            return;
        }

        // Validate textarea exists before processing
        const textarea = document.getElementById(textareaId);
        if (!textarea) {
            console.error('[CONFIG_FORM] parseStellariumHorizon: Target textarea not found:', textareaId);
            await novaAlert(window.t('horizon_field_not_found'));
            fileInput.value = '';
            return;
        }

        console.log('[CONFIG_FORM] Parsing .hzn file:', file.name, '-> textarea:', textareaId);

        const reader = new FileReader();

        reader.onerror = async function(e) {
            console.error('[CONFIG_FORM] FileReader error:', e.target.error);
            await novaAlert(window.t('error_reading_file'));
            fileInput.value = '';
        };

        reader.onload = async function(e) {
            const lines = e.target.result.split(/\r?\n/);
            let points = [];

            for (const line of lines) {
                const trimmed = line.trim();
                if (!trimmed || trimmed.startsWith('#') || trimmed.startsWith(';')) continue;
                const parts = trimmed.split(/[\s,]+/);
                if (parts.length >= 2) {
                    const az = parseFloat(parts[0]);
                    const alt = parseFloat(parts[1]);
                    if (!isNaN(az) && !isNaN(alt)) {
                        points.push([Math.round(az * 10) / 10, Math.round(alt * 10) / 10]);
                    }
                }
            }

            if (points.length === 0) {
                console.warn('[CONFIG_FORM] No valid horizon data found in file');
                await novaAlert(window.t('no_valid_horizon_data'));
                fileInput.value = '';
                return;
            }

            // Sort by azimuth
            points.sort((a, b) => a[0] - b[0]);

            // Simplify if too many points: keep every Nth to get ~100
            if (points.length > 100) {
                const step = Math.ceil(points.length / 100);
                const simplified = [];
                for (let i = 0; i < points.length; i += step) {
                    simplified.push(points[i]);
                }
                // Always include the last point
                if (simplified[simplified.length - 1] !== points[points.length - 1]) {
                    simplified.push(points[points.length - 1]);
                }
                points = simplified;
            }

            const formatted = '[' + points.map(p => '[' + p[0] + ', ' + p[1] + ']').join(', ') + ']';
            textarea.value = formatted;
            console.log('[CONFIG_FORM] Successfully parsed', points.length, 'horizon points');
            fileInput.value = '';
        };
        reader.readAsText(file);
    }

    // --- Offline sky storage (Configuration -> General) ----------------------
    //
    // The section renders server-side; these three handlers keep it true after
    // a change: the limit saves, Clear empties the viewed tiles, and both patch
    // the usage line in place. The size formatter here mirrors
    // nova.blueprints.offline_sky.format_gb -- 1 GB = 1024 MB, one decimal
    // below 10 GB -- so the number the page renders and the number JS writes
    // never disagree.

    const OFFLINE_SKY_GB = 1024 * 1024 * 1024;

    function formatSkySize(bytes) {
        const value = Number(bytes) || 0;
        const gb = value / OFFLINE_SKY_GB;
        if (gb > 0 && gb < 1) return Math.round(value / (1024 * 1024)) + ' MB';
        if (gb < 10) {
            const text = gb.toFixed(1).replace(/\.0$/, '');
            return (text || '0') + ' GB';
        }
        return Math.round(gb) + ' GB';
    }

    // A limit in MiB as its selector label ("2 GB" / "2 GB" / "25 GB").
    function formatSkyLimit(mb) {
        if (mb === null || mb === undefined) return window.t('none');
        return formatSkySize(Number(mb) * 1024 * 1024);
    }

    function initOfflineSkyStorage() {
        const section = document.getElementById('offline-sky-section');
        if (!section || section.dataset.skyReady === '1') return;
        section.dataset.skyReady = '1';

        const usageEl = document.getElementById('offline-sky-usage');
        const limitEl = document.getElementById('offline-sky-limit');
        const clearBtn = document.getElementById('offline-sky-clear');
        const overEl = document.getElementById('offline-sky-over-limit');
        const noLimitEl = document.getElementById('offline-sky-no-limit-note');
        const csrf = section.dataset.csrf || '';
        const presets = JSON.parse(section.dataset.presets || '[]');

        // The "keeps about 1 GB free" sentence only holds for "No limit": with a
        // limit chosen, the limit is what bounds the store, not the disk.
        function applyNoLimitNote(limitMb) {
            const noLimit = limitMb === null || limitMb === undefined;
            noLimitEl.classList.toggle('hidden', !noLimit);
        }

        // --- toasts: reuse the page's stack (base.js dismisses on the countdown) ---
        function skyToast(message, kind) {
            const stack = document.getElementById('flash-message-container');
            if (!stack) return;
            const toast = document.createElement('div');
            toast.className = 'flash-message nova-toast nova-toast--' + (kind || 'success');
            toast.innerHTML =
                '<span class="nova-toast-text"></span>' +
                '<button type="button" class="nova-toast-close" aria-label="Dismiss">&#215;</button>' +
                '<span class="nova-toast-bar" aria-hidden="true"></span>';
            toast.querySelector('.nova-toast-text').textContent = message;
            stack.appendChild(toast);
        }

        // --- render one status snapshot into the section ---
        function applyStatus(data) {
            if (!data) return;
            const noLimit = data.limit_mb === null || data.limit_mb === undefined;
            // Two sentences, not one with a substituted "No limit": "Using 1.7 GB
            // of No limit" reads as "of nothing". Which one shows is decided by
            // the limit, exactly like the hint line below it.
            usageEl.textContent = noLimit
                ? window.t('offline_sky_usage_no_limit', { used: formatSkySize(data.used) })
                : window.t('offline_sky_usage', {
                      used: formatSkySize(data.used), limit: formatSkyLimit(data.limit_mb)
                  });
            applyLimitOptions(data.limit_mb);
            applyNoLimitNote(data.limit_mb);
            const pinned = data.pinned || 0;
            const over = data.limit_mb !== null && data.limit_mb !== undefined
                && pinned > data.limit_mb * 1024 * 1024;
            overEl.textContent = over ? window.t('offline_sky_over_limit', {
                pinned: formatSkySize(pinned)
            }) : '';
            overEl.classList.toggle('hidden', !over);
        }

        // The selector always states the limit in effect: presets, plus the
        // current value when it is not one of them (the env default), which
        // goes away the moment a preset is chosen.
        function applyLimitOptions(limitMb) {
            const isCustom = limitMb !== null && limitMb !== undefined
                && presets.indexOf(Number(limitMb)) === -1;
            Array.prototype.forEach.call(limitEl.querySelectorAll('option[data-custom]'),
                function (opt) { opt.remove(); });
            if (isCustom) {
                const opt = document.createElement('option');
                opt.value = String(limitMb);
                opt.dataset.custom = '1';
                opt.textContent = formatSkyLimit(limitMb);
                limitEl.insertBefore(opt, limitEl.querySelector('option[value="none"]'));
            }
            limitEl.value = (limitMb === null || limitMb === undefined)
                ? 'none' : String(limitMb);
        }

        function postJson(url, payload) {
            return fetch(url, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf },
                credentials: 'same-origin',
                body: JSON.stringify(payload || {})
            });
        }

        // A pass in another process was still running when the route answered,
        // so the numbers in hand are not the settled ones. Ask again until it
        // reports finished, then leave the section on the final status -- the
        // over-limit warning is derived from those numbers, so it must be built
        // from the last word, never from a mid-eviction snapshot.
        async function pollUntilSettled() {
            const DEADLINE = Date.now() + 20000;
            while (Date.now() < DEADLINE) {
                await new Promise(function (r) { setTimeout(r, 700); });
                try {
                    const resp = await fetch(section.dataset.statusUrl,
                                             { credentials: 'same-origin' });
                    if (!resp.ok) return null;
                    const data = await resp.json();
                    applyStatus(data);
                    if (!data.evicting) return data;
                } catch (e) {
                    return null;    // network hiccup: leave the last state showing
                }
            }
            return null;
        }

        // --- limit ---
        limitEl.addEventListener('change', async function () {
            const previous = limitEl.dataset.saved || limitEl.value;
            limitEl.disabled = true;
            try {
                const resp = await postJson(section.dataset.limitUrl, { limit: limitEl.value });
                const data = await resp.json().catch(function () { return null; });
                if (!resp.ok) {
                    skyToast(resp.status === 503 ? window.t('offline_sky_read_only')
                                                 : window.t('offline_sky_save_failed'), 'error');
                    limitEl.value = previous;           // put the old choice back
                    if (data) applyStatus(data);
                    return;
                }
                applyStatus(data);
                limitEl.dataset.saved = limitEl.value;
                if (data.evicting) {
                    skyToast(window.t('offline_sky_busy'), 'warning');
                    await pollUntilSettled();
                } else {
                    skyToast(window.t('offline_sky_limit_saved'), 'success');
                }
            } catch (e) {
                console.error('[CONFIG_FORM] offline sky limit failed:', e);
                skyToast(window.t('offline_sky_save_failed'), 'error');
                limitEl.value = previous;
            } finally {
                limitEl.disabled = false;
            }
        });

        // --- clear viewed tiles ---
        clearBtn.addEventListener('click', async function () {
            // The confirm button names the action; the cancel label is the
            // dialog's own (nova-modal.js defaults it, untranslated there).
            const ok = await novaConfirm(window.t('offline_sky_clear_confirm'), {
                confirmLabel: window.t('offline_sky_clear_action'), danger: true
            });
            if (!ok) return;
            clearBtn.disabled = true;
            try {
                const resp = await postJson(section.dataset.clearUrl, {});
                const data = await resp.json().catch(function () { return null; });
                if (!resp.ok) {
                    skyToast(window.t('error'), 'error');
                    return;
                }
                applyStatus(data);
                skyToast(data.cleared ? window.t('offline_sky_cleared')
                                      : window.t('offline_sky_busy'),
                         data.cleared ? 'success' : 'warning');
            } catch (e) {
                console.error('[CONFIG_FORM] offline sky clear failed:', e);
                skyToast(window.t('error'), 'error');
            } finally {
                clearBtn.disabled = false;
            }
        });

        // Remember the server's value so a failed change can be undone, and
        // settle the two conditioned lines from what the server rendered.
        limitEl.dataset.saved = limitEl.value;
        const initialLimit = limitEl.value === 'none' ? null : Number(limitEl.value);
        applyLimitOptions(initialLimit);
        applyNoLimitNote(initialLimit);
    }
