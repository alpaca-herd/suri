@ The whole "kernel" that the shell sees. It is ordinary ARM code and is translated to glyph
@ rules like everything else. Only six things need hardware, reached with their own SVC:
@   svc #0  enter here (from user code)      svc #1  return to user code
@   svc #2  print the character in r0        svc #3  wait for a key, into r0
@   svc #4  halt                         svc #5  set the thread pointer to r0
@ User registers other than r0 are preserved. r7 holds the call number, as on Linux.
        .syntax unified
        .arch   armv6
        .arm
        .text
        .globl  entry
entry:  push    {r1, r2, r3, lr}
        cmp     r7, #146
        beq     writev
        cmp     r7, #4
        beq     write
        cmp     r7, #3
        beq     read
        cmp     r7, #192
        beq     mmap
        cmp     r7, #45
        beq     brk
        cmp     r7, #183
        beq     getcwd
        cmp     r7, #1
        cmpne   r7, #248
        beq     halt
        cmp     r7, #54                 @ ioctl: not a terminal
        moveq   r0, #-25
        beq     done
        ldr     r1, =known
1:      ldrb    r2, [r1], #1
        cmp     r2, r7, lsr #1          @ pairs of neighbouring numbers share an entry
        beq     zero
        cmp     r2, #0
        bne     1b
        sub     r1, r7, #20             @ getpid, and what a lone root process gets
        cmp     r1, #0
        cmpne   r1, #236                @ 256, set_tid_address
        moveq   r0, #1
        beq     done
        sub     r1, r7, #0xf0000        @ the ARM-specific set_tls
        cmp     r1, #5
        svceq   #5
        beq     zero
        ldr     r1, =paths
2:      ldrh    r2, [r1], #2
        cmp     r2, r7
        moveq   r0, #-2                 @ ENOENT: there is no file system
        beq     done
        cmp     r2, #0
        bne     2b
        mov     r0, #-38                @ ENOSYS
        b       done
zero:   mov     r0, #0
done:   pop     {r1, r2, r3, lr}
        svc     #1

@ Terminal output. File descriptors 1 and 2 are the screen.
write:  sub     r3, r0, #1
        cmp     r3, #1
        bhi     badf
        bl      show
        ldr     r0, [sp, #4]            @ the r2 of the caller: everything was written
        b       done
badf:   mov     r0, #-9
        b       done

writev: sub     r3, r0, #1
        cmp     r3, #1
        bhi     badf
        push    {r4, r5, r6}
        mov     r4, r1
        mov     r5, r2
        mov     r6, #0
1:      subs    r5, r5, #1
        bmi     2f
        ldm     r4!, {r1, r2}
        add     r6, r6, r2
        bl      show
        b       1b
2:      mov     r0, r6
        pop     {r4, r5, r6}
        b       done

@ Shows r2 characters at r1. A line that is too long goes on in the next row, once another character
@ follows. A tab becomes spaces. Other control characters are dropped, and so is all beyond ASCII.
show:   push    {r4, r5, r6, lr}
        ldr     r6, =state
        ldr     r4, [r6, #8]            @ column
        ldr     r5, [r6, #12]           @ columns per row
1:      subs    r2, r2, #1
        bmi     8f
        ldrb    r0, [r1], #1
        sub     r3, r0, #32
        cmp     r3, #95
        bhs     3f
        cmp     r4, r5
        blo     2f
        mov     r4, r0
        mov     r0, #10
        svc     #2
        mov     r0, r4
        mov     r4, #0
2:      svc     #2
        add     r4, r4, #1
        b       1b
3:      cmp     r0, #10
        bne     4f
        svc     #2
        mov     r4, #0
        b       1b
4:      cmp     r0, #9
        bne     1b
        mov     r0, #32
5:      cmp     r4, r5
        bhs     1b
        svc     #2
        add     r4, r4, #1
        tst     r4, #7
        bne     5b
        b       1b
8:      str     r4, [r6, #8]
        pop     {r4, r5, r6, pc}

@ Terminal input: one line per call, echoed.
read:   cmp     r0, #0
        bne     badf
        push    {r4, r5}
        mov     r4, r1
        add     r5, r1, r2
1:      cmp     r4, r5
        bhs     2f
        svc     #3
        strb    r0, [r4], #1
        sub     r1, r4, #1
        mov     r2, #1
        bl      show
        ldrb    r0, [r4, #-1]
        cmp     r0, #10
        bne     1b
2:      ldr     r0, [sp, #8]            @ the r1 of the caller: where the line begins
        sub     r0, r4, r0
        pop     {r4, r5}
        b       done

@ Memory.
brk:    ldr     r1, =state
        ldr     r2, [r1]
        cmp     r0, r2
        blo     1f
        cmp     r0, #0x200000
        strls   r0, [r1]
1:      ldr     r0, [r1]
        b       done

mmap:   tst     r3, #0x10               @ MAP_FIXED
        bne     done
        ldr     r3, =state
        ldr     r0, [r3, #4]
        add     r1, r1, #4080
        add     r1, r1, #15
        lsr     r1, r1, #12
        add     r1, r0, r1, lsl #12
        str     r1, [r3, #4]
        b       done

getcwd: mov     r2, #'/'
        strb    r2, [r0]
        mov     r2, #0
        strb    r2, [r0, #1]
        mov     r0, #2
        b       done

halt:   svc     #4
        b       halt

@ r3:r2 = r0 * r1, used for umull. Clobbers r0, r1, r12 and the flags.
        .globl  multiply
multiply:
        lsr     r12, r0, #16
        lsr     r3, r1, #16
        bic     r0, r0, r12, lsl #16
        bic     r1, r1, r3, lsl #16
        mul     r2, r0, r1
        mul     r0, r3, r0
        mul     r1, r12, r1
        mul     r3, r12, r3
        adds    r0, r0, r1
        addcs   r3, r3, #0x10000
        adds    r2, r2, r0, lsl #16
        adc     r3, r3, r0, lsr #16
        svc     #1

        .ltorg
@ Calls that succeed and do nothing: rt_sigaction, rt_sigprocmask, getuid32 to getegid32, munmap,
@ mprotect, madvise, close, getppid. Each byte stands for two neighbouring numbers.
known:  .byte   174 / 2, 200 / 2, 198 / 2, 202 / 2, 90 / 2, 124 / 2, 220 / 2, 6 / 2, 64 / 2, 0
        .balign 2
paths:  .hword  5, 322, 33, 195, 196, 197, 12, 0
        .balign 4
state:  .word   0, 0, 0, 80             @ heap end, next free mapping, column, columns per row

@ The same for signed factors, used for smull. Two's complement needs two corrections.
        .globl  multiply_signed
multiply_signed:
        and     r12, r1, r0, asr #31
        and     r3, r0, r1, asr #31
        add     r12, r12, r3
        push    {r12}
        lsr     r12, r0, #16
        lsr     r3, r1, #16
        bic     r0, r0, r12, lsl #16
        bic     r1, r1, r3, lsl #16
        mul     r2, r0, r1
        mul     r0, r3, r0
        mul     r1, r12, r1
        mul     r3, r12, r3
        adds    r0, r0, r1
        addcs   r3, r3, #0x10000
        adds    r2, r2, r0, lsl #16
        adc     r3, r3, r0, lsr #16
        pop     {r12}
        sub     r3, r3, r12
        svc     #1
