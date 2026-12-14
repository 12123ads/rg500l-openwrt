// Linux 5.15.150, mtk_sgmii_setup_mode_an + 0x94.
// Read from the same MAC register (offset 0x10000) as the following write.
// Retain the board's original 0x301 mask and calling convention.
mov     w1, #0
mov     x0, x22
movk    w1, #1, lsl #16
