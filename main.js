(function () {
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
        document.addEventListener("keydown", (e) => {
            if (e.key === "Escape") closeMobileNav();
        });
    }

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
