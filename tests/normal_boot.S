/* SPDX-License-Identifier: GPL-2.0-only */
/* Fixed-length normal boot request, private verified Preloader, qemu-arm.
 * Only the string handler, RAM state and a stdout sink. No USB or loader. */
.syntax unified
.thumb
.section .result,"aw",%progbits
.org 0xaec
mode: .word 255
.space 12
flag: .word 255
frame: .space 8
request: .word frame, 8
sink: .word capture
context: .word 0, 0, sink
.text
.global _start
.thumb_func
_start:
    movs r0, #0
    ldr r1, =frame
    movs r2, #8
    movs r7, #3
    svc #0
    cmp r0, #8
    bne failed
    ldr r0, =context
    ldr r1, =request
    mov r2, r0
    bl handler
    ldr r1, =mode
    strb r0, [r1, #1]
    ldr r2, =flag
    ldrb r2, [r2]
    strb r2, [r1, #2]
    movs r0, #1
    movs r2, #3
    movs r7, #4
    svc #0
    movs r0, #0
    b exit
failed:
    movs r0, #1
exit:
    movs r7, #1
    svc #0
.thumb_func
capture:
    push {r7, lr}
    mov r2, r1
    mov r1, r0
    movs r0, #1
    movs r7, #4
    svc #0
    pop {r7, pc}
.ltorg

.macro fragment start, end
    .org \start - 0x201000
    .incbin "program", \start - 0x200ec0, \end - \start
.endm

.org 0x21695c - 0x201000
.thumb_func
handler:
fragment 0x21695c, 0x2169d2
    udf #0  /* never enter other command handlers */
fragment 0x216ae4, 0x216af8
fragment 0x216c08, 0x216c20
fragment 0x216c4c, 0x216c54
.org 0x223de6 - 0x201000
    bx lr   /* log */
fragment 0x224f04, 0x224f14
fragment 0x224f2a, 0x224f4c
fragment 0x22db94, 0x22dbb2
