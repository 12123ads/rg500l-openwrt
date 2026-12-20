/* SPDX-License-Identifier: GPL-2.0-only */
/* Only for qemu-arm user mode. Link at the original Thumb addresses so the
 * selected instructions and their PC-relative branches need no relocation.
 * No startup vector, device drivers, physical registers or flash operations.
 * "program" is supplied privately after digest verification. */
.syntax unified
.thumb

.section .state,"aw",%progbits
.org 0xa4c
status:     .word 0
rgu_mode:   .word 0
full_reset: .byte 0
abnormal:   .byte 0
reason:     .byte 0
slots:      .space 8  /* priority, retry, success, update for A and B */
.balign 4
control:
    .byte 0,65,66,48,255,255,255,255
    .space 24
result:
    .space 12  /* loader_ext name */
    .space 9   /* both slot records after reset classification, USB branch */

.section .flag,"aw",%progbits
.org 0x1c
.incbin "program", 0x23801c - 0x200ec0, 1

.text
.macro original start, end
    .org \start - 0x201000
    .incbin "program", \start - 0x200ec0, \end - \start
.endm

#ifdef READ_MIRRORS
/* Original metadata_read and metadata_saved addresses, followed by our trace.
 * No partition content is returned from the host, only test vectors. */
.section .cache,"aw",%progbits
cache:
    .word 0
    .space 32
reads:
    .byte 0
repair_index:
    .byte 255
repair_payload:
    .space 32
.balign 4
input:
    .space 128
failures:
    .byte 0
.balign 4
record:
    .space 32
block_device:
    .word 0, 4096, 262144
partition:
    .space 28  /* the test medium starts at this partition */
.text

.global _start
.thumb_func
_start:
    movs r0, #0
    ldr r1, =input
    movs r2, #129
    movs r7, #3
    svc #0
    cmp r0, #129
    bne failed
    ldr r0, =record
    movs r1, #0
    bl read_mirrors
    movs r0, #1
    ldr r1, =cache
    movs r2, #70
    movs r7, #4
    svc #0
    cmp r0, #70
    bne failed
    movs r0, #0
    b exit
failed:
    movs r0, #1
exit:
    movs r7, #1
    svc #0

.thumb_func
mirror_index:
    cmp r3, #0
    bne failed
    ubfx r0, r2, #0, #18
    cmp.w r0, #2048
    bne failed
    lsrs r2, r2, #18
    cmp r2, #4
    bhs failed
    bx lr
.ltorg

/* Observe a requested repair and report failure, never perform the write. */
.org 0x20159c - 0x201000
    push {r4, lr}
    bl mirror_index
    ldr r0, =repair_index
    strb r2, [r0]
    ldr r0, =repair_payload
    ldr r1, [sp, #8]
    movs r2, #32
    bl copy
    mov.w r0, #-1
    pop {r4, pc}
.ltorg

.org 0x201640 - 0x201000
.thumb_func
read_mirrors:
original 0x201640, 0x201772  /* read path only */
    udf #0                   /* no normal metadata write path */
original 0x2017d0, 0x2017fc  /* literals */

.org 0x205db4 - 0x201000   /* blkdev_get */
    ldr r0, =block_device
    bx lr
.ltorg
.org 0x205dd0 - 0x201000   /* blkdev_read */
    push {r4, lr}
    bl mirror_index
    ldr r0, [sp, #8]
    cmp r0, #32
    bne.w failed
    movs r3, #1
    lsls r3, r2
    ldr r0, =reads
    ldrb r1, [r0]
    orrs r1, r3
    strb r1, [r0]
    ldr r0, =failures
    ldrb r0, [r0]
    tst r0, r3
    bne read_failed
    ldr r0, [sp, #12]
    ldr r1, =input
    add.w r1, r1, r2, lsl #5
    movs r2, #32
    bl copy
    movs r0, #0
    pop {r4, pc}
read_failed:
    mov.w r0, #-1
    pop {r4, pc}
.ltorg
.org 0x220440 - 0x201000   /* part_get */
    ldr r0, =partition
    bx lr
.ltorg
#else
.global _start
.thumb_func
_start:
    movs r0, #0
    ldr r1, =status
    movs r2, #19
    movs r7, #3
    svc #0
    cmp r0, #19
    bne fail
    ldr r0, =control+8
    ldr r1, =slots
    movs r2, #8
    bl copy
    bl select_slot
    sub sp, #0x50
    bl loader_name
    add sp, #0x50
    bl classify_reset
    ldr r6, =result
    add r0, r6, #12
    ldr r1, =control+8
    movs r2, #8
    bl copy
    ldr r3, =reason
    ldrb r3, [r3]
    movs r5, #1   /* no physical short */
    bl usb_branch
    strb r0, [r6, #20]
    movs r0, #1
    mov r1, r6
    movs r2, #21
    movs r7, #4
    svc #0
    cmp r0, #21
    bne fail
    movs r0, #0
    b done
fail:
    movs r0, #1
done:
    movs r7, #1
    svc #0
.ltorg

/* Substitute the entire storage API with a single synthetic RAM record. */
.org 0x201640 - 0x201000
    push {r4, lr}
    mov r2, r0
    ldr r3, =control
    cmp r1, #0
    ite eq
    moveq r1, r3
    movne r1, r2
    it ne
    movne r0, r3
    movs r2, #32
    bl copy
    movs r0, #0
    pop {r4, pc}
.ltorg
original 0x2017fc, 0x201bb0  /* suffix, retry, rollback, validity, update type */
original 0x20616c, 0x2061b4
.thumb_func
select_slot:
original 0x2061b4, 0x2062d8  /* ab_ota_boot_check */

.org 0x215930 - 0x201000
.thumb_func
usb_branch:
original 0x215930, 0x21593a  /* usb_handshake after reading reason */
    movs r0, #1
    bx lr
.org 0x215a0e - 0x201000
    movs r0, #0
    bx lr

/* Stop at the name passed to the partition lookup, before any loader I/O. */
.org 0x21701a - 0x201000
.thumb_func
loader_name:
    push {r4, lr}
original 0x21701c, 0x217048
    mov r1, r0
    ldr r0, =result
    movs r2, #12
    bl copy
    pop {r4, pc}
.ltorg
original 0x217196, 0x2171ac
original 0x2171f8, 0x217200
original 0x217240, 0x217248

.org 0x22149a - 0x201000
    pop {r4, pc}
.org 0x2216f2 - 0x201000
.thumb_func
classify_reset:
    push {r4, lr}
original 0x2216f4, 0x221732  /* WDT path in platform_init */
    pop {r4, pc}
original 0x221790, 0x2217a8
#endif
.org 0x223de6 - 0x201000
    bx lr                   /* suppress firmware console */
.org 0x224038 - 0x201000
    ldr r0, =abnormal
    ldrb r0, [r0]
    bx lr
.ltorg
original 0x224f14, 0x224f2a
.org 0x224f5c - 0x201000
.thumb_func
copy:
original 0x224f5c, 0x224f90
.org 0x226eb4 - 0x201000
    ldr r0, =status
    ldr r0, [r0]
    bx lr
.ltorg
original 0x226fc0, 0x226fec
.org 0x227090 - 0x201000
    ldr r0, =full_reset
    ldrb r0, [r0]
    bx lr
.ltorg
original 0x2270a0, 0x2270e8  /* mtk_wdt_boot_check */
original 0x22a754, 0x22a758  /* magic */
original 0x22ae2c, 0x22ae34  /* suffix pointers */
original 0x22de7a, 0x22de94  /* loader_ext names */
original 0x22e310, 0x22e31a  /* suffixes */
