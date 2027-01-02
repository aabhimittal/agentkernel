# Lesson 1: the first instructions. The boot loader finds this header, loads us at 1 MB and jumps to entry.
.section .multiboot, "a"
.align 4
.long 0x1BADB002, 3, -(0x1BADB002 + 3)     # magic, "tell me how much memory there is", checksum

.text
.global entry
entry:
    mov $boot_stack_top, %esp              # C needs a stack before anything else
    push %ebx                              # what the boot loader told us
    push %eax                              # proof that it was a boot loader
    call kmain                             # never returns

# Lesson 4: interrupts. The CPU jumps to one of these 256 entries when a key is pressed, the clock ticks, a program
# divides by zero, or a program asks for something with "int $0x80". Each one notes its number and joins the common path.
.altmacro
.macro entry_for n
    .align 16
vector_\n:
    .if !(\n == 8 || (\n >= 10 && \n <= 14) || \n == 17 || \n == 21 || \n == 29 || \n == 30)
    push $0                                # the CPU pushes an error code for some numbers only; make them all alike
    .endif
    push $\n
    jmp common
.endm
.macro address_of n
    .long vector_\n
.endm

.set i, 0
.rept 256
    entry_for %i
    .set i, i + 1
.endr

common:
    pusha                                  # save everything the program had
    push %ds
    mov $0x10, %ax                         # the kernel's own data segment
    mov %ax, %ds
    mov %ax, %es
    cld
    push %esp                              # argument: where we saved it all (struct regs)
    call interrupt                         # returns whose saved registers to load. That is the whole context switch.
    mov %eax, %esp
    pop %eax
    mov %ax, %ds
    mov %ax, %es
    popa
    add $8, %esp                           # the number and the error code
    iret

.global load_tables
load_tables:                               # load_tables(gdt, idt)
    mov 4(%esp), %eax
    lgdt (%eax)
    mov 8(%esp), %eax
    lidt (%eax)
    mov $0x10, %ax
    mov %ax, %ds
    mov %ax, %es
    mov %ax, %fs
    mov %ax, %gs
    mov %ax, %ss
    ljmp $0x08, $1f
1:  mov $0x28, %ax
    ltr %ax
    ret

.section .rodata
.global vectors
vectors:
.set i, 0
.rept 256
    address_of %i
    .set i, i + 1
.endr

.data
.align 4
.global memory_disk                        # the files to start with, and the whole disk if there is no real one
memory_disk: .incbin "fresh.img"

.bss
.align 16
    .skip 16384
boot_stack_top:
.section .note.GNU-stack, "", @progbits
