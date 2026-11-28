(function () {
    const STORAGE_KEY = "btc_inquiry_list";
    const body = document.body;
    const whatsappDigits = (body.dataset.whatsapp || "").replace(/\D/g, "");
    const companyName = body.dataset.company || "BALAJI TRADING COMPANY";
    const siteUrl = (body.dataset.siteUrl || window.location.origin).replace(/\/+$/, "");

    // ---------------- Mobile Header Menu ----------------
    const mobileToggle = document.getElementById("mobileNavToggle");
    const headerNav = document.getElementById("headerNav");
    function closeMobileNav() {
        if (!mobileToggle || !headerNav) return;
        headerNav.classList.remove("nav-open");
        mobileToggle.setAttribute("aria-expanded", "false");
    }

    if (mobileToggle && headerNav) {
        mobileToggle.addEventListener("click", () => {
            const isOpen = headerNav.classList.toggle("nav-open");
            mobileToggle.setAttribute("aria-expanded", isOpen ? "true" : "false");
        });
        headerNav.querySelectorAll("a, button").forEach((el) => {
            el.addEventListener("click", () => {
                if (window.innerWidth <= 768) closeMobileNav();
            });
        });
        document.addEventListener("click", (e) => {
            if (headerNav.classList.contains("nav-open") && !e.target.closest(".site-header")) {
                closeMobileNav();
            }
        });
    }

    // ---------------- Inquiry List Drawer ----------------
    const drawer = document.getElementById("inquiryDrawer");
    const backdrop = document.getElementById("inquiryBackdrop");
    const openBtn = document.getElementById("openInquiryBtn");
    const openBtnMobile = document.getElementById("openInquiryBtnMobile");
    const closeBtn = document.getElementById("closeInquiryBtn");
    const countBadge = document.getElementById("inquiryCount");
    const countBadgeMobile = document.getElementById("inquiryCountMobile");
    const itemsBox = document.getElementById("inquiryItems");
    const sendAllBtn = document.getElementById("sendAllWhatsAppBtn");
    const clearBtn = document.getElementById("clearInquiryBtn");

    function loadList() {
        try {
            return JSON.parse(localStorage.getItem(STORAGE_KEY) || "[]");
        } catch (_err) {
            return [];
        }
    }

    function saveList(list) {
        localStorage.setItem(STORAGE_KEY, JSON.stringify(list));
    }

    function renderList() {
        const list = loadList();
        if (countBadge) countBadge.textContent = String(list.length);
        if (countBadgeMobile) countBadgeMobile.textContent = String(list.length);
        if (!itemsBox) return;

        if (list.length === 0) {
            itemsBox.innerHTML = '<p class="muted">No items selected yet. Click "+ Add to Inquiry List" on any product.</p>';
            return;
        }

        itemsBox.innerHTML = "";
        list.forEach((item, index) => {
            const row = document.createElement("div");
            row.className = "drawer-item";

            const info = document.createElement("div");
            const title = document.createElement("strong");
            title.textContent = item.name;
            const meta = document.createElement("small");
            meta.textContent = [item.sku ? "SKU: " + item.sku : "", item.unit].filter(Boolean).join(" • ");
            info.appendChild(title);
            info.appendChild(meta);

            const removeBtn = document.createElement("button");
            removeBtn.type = "button";
            removeBtn.className = "btn btn-ghost btn-sm";
            removeBtn.textContent = "Remove";
            removeBtn.addEventListener("click", () => {
                const updated = loadList();
                updated.splice(index, 1);
                saveList(updated);
                renderList();
            });

            row.appendChild(info);
            row.appendChild(removeBtn);
            itemsBox.appendChild(row);
        });
    }

    function openDrawer() {
        if (!drawer || !backdrop) return;
        closeMobileNav();
        renderList();
        drawer.classList.add("open");
        drawer.setAttribute("aria-hidden", "false");
        backdrop.hidden = false;
        document.body.classList.add("drawer-open");
    }

    function closeDrawer() {
        if (!drawer || !backdrop) return;
        drawer.classList.remove("open");
        drawer.setAttribute("aria-hidden", "true");
        backdrop.hidden = true;
        document.body.classList.remove("drawer-open");
    }

    if (openBtn) openBtn.addEventListener("click", openDrawer);
    if (openBtnMobile) openBtnMobile.addEventListener("click", openDrawer);
    if (closeBtn) closeBtn.addEventListener("click", closeDrawer);
    if (backdrop) backdrop.addEventListener("click", closeDrawer);
    document.addEventListener("keydown", (e) => {
        if (e.key === "Escape") {
            closeDrawer();
            closeMobileNav();
        }
    });

    document.querySelectorAll(".add-inquiry-btn").forEach((btn) => {
        btn.addEventListener("click", () => {
            const item = {
                id: btn.dataset.id,
                name: btn.dataset.name,
                sku: btn.dataset.sku || "",
                unit: btn.dataset.unit || ""
            };
            const list = loadList();
            if (!list.some((x) => x.id === item.id)) {
                list.push(item);
                saveList(list);
            }
            renderList();
            const original = btn.textContent;
            btn.textContent = "Added to List";
            setTimeout(() => {
                btn.textContent = original;
            }, 1200);
        });
    });

    if (clearBtn) {
        clearBtn.addEventListener("click", () => {
            saveList([]);
            renderList();
        });
    }

    if (sendAllBtn) {
        sendAllBtn.addEventListener("click", () => {
            const list = loadList();
            if (list.length === 0) {
                alert("Please add at least one item to your Inquiry List first.");
                return;
            }
            const lines = list.map((item, i) => {
                const extra = [item.sku ? "SKU: " + item.sku : "", item.unit].filter(Boolean).join(", ");
                const adminLink = `${siteUrl}/admin/products/${item.id}/edit`;
                return `${i + 1}. ${item.name}${extra ? " (" + extra + ")" : ""}\n   Admin Link: ${adminLink}`;
            });
            const message = `Hello ${companyName}, please share MRP & discount prices for these items:\n` + lines.join("\n");
            const url = `https://wa.me/${whatsappDigits}?text=${encodeURIComponent(message)}`;
            window.open(url, "_blank", "noopener,noreferrer");
        });
    }

    renderList();

    // ---------------- Admin Copy Quote Helper ----------------
    const copyQuoteBtn = document.getElementById("copyQuoteBtn");
    if (copyQuoteBtn) {
        copyQuoteBtn.addEventListener("click", async () => {
            const text = copyQuoteBtn.dataset.quote || "";
            if (!text) return;
            try {
                if (navigator.clipboard && navigator.clipboard.writeText) {
                    await navigator.clipboard.writeText(text);
                } else {
                    const ta = document.createElement("textarea");
                    ta.value = text;
                    document.body.appendChild(ta);
                    ta.select();
                    document.execCommand("copy");
                    document.body.removeChild(ta);
                }
                const oldLabel = copyQuoteBtn.textContent;
                copyQuoteBtn.textContent = "Copied! Paste on WhatsApp";
                setTimeout(() => {
                    copyQuoteBtn.textContent = oldLabel;
                }, 1800);
            } catch (_err) {
                alert(text);
            }
        });
    }

    // ---------------- Admin Product Form Enhancements ----------------
    const imageInput = document.getElementById("image");
    const previewImg = document.getElementById("imagePreviewImg");
    const previewPlaceholder = document.getElementById("imagePreviewPlaceholder");

    if (imageInput && previewImg) {
        imageInput.addEventListener("change", () => {
            const file = imageInput.files && imageInput.files[0];
            if (!file) return;
            const reader = new FileReader();
            reader.onload = (e) => {
                previewImg.src = e.target.result;
                previewImg.hidden = false;
                if (previewPlaceholder) previewPlaceholder.hidden = true;
            };
            reader.readAsDataURL(file);
        });
    }

    const mrpInput = document.getElementById("mrp_price");
    const discountInput = document.getElementById("discount_price");
    const discountPreview = document.getElementById("discountPreview");

    function updateDiscountPreview() {
        if (!mrpInput || !discountInput || !discountPreview) return;
        const mrp = parseFloat(mrpInput.value || "0");
        const disc = parseFloat(discountInput.value || "0");
        if (mrp > 0 && disc > mrp) {
            discountPreview.textContent = "Invalid (> MRP)";
            discountPreview.style.background = "#fee2e2";
            discountPreview.style.color = "#991b1b";
            return;
        }
        discountPreview.style.background = "#dcfce7";
        discountPreview.style.color = "#166534";
        if (mrp > 0 && disc >= 0 && disc < mrp) {
            const pct = Math.round(((mrp - disc) / mrp) * 100);
            discountPreview.textContent = `${pct}% OFF`;
        } else {
            discountPreview.textContent = "0% OFF";
        }
    }

    if (mrpInput && discountInput) {
        mrpInput.addEventListener("input", updateDiscountPreview);
        discountInput.addEventListener("input", updateDiscountPreview);
        updateDiscountPreview();
    }
})();
