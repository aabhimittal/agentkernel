CFLAGS = -m32 -march=i386 -std=gnu11 -O2 -Wall -Wextra -Werror -ffreestanding -fno-pie -fno-stack-protector -fno-asynchronous-unwind-tables \
         -fcf-protection=none -mgeneral-regs-only
LD = ld -m elf_i386 --build-id=none --no-warn-rwx-segments
KERNEL = boot screen memory interrupts process lib
QEMU = qemu-system-i386 -m 64 -no-reboot

build/ringos.elf: $(KERNEL:%=build/%.o) kernel.ld
	$(LD) -T kernel.ld -o $@ $(KERNEL:%=build/%.o)
build/%.o: %.c kernel.h shared.h | build
	gcc $(CFLAGS) -c $< -o $@
build/boot.o: boot.S build/programs.bin | build
	gcc $(CFLAGS) -Ibuild -Wa,-Ibuild -c $< -o $@
# the programs are linked for the address they see in user space, then packed into the kernel as plain bytes
build/programs.bin: build/programs.o build/lib.o programs.ld
	$(LD) -T programs.ld -o build/programs.elf build/programs.o build/lib.o
	objcopy -O binary --set-section-flags .bss=alloc,load,contents build/programs.elf $@
build: ; mkdir -p build

.PHONY: run terminal test iso video clean
run: build/ringos.elf ; $(QEMU) -kernel $<
terminal: build/ringos.elf ; $(QEMU) -kernel $< -display none -serial mon:stdio
test: build/ringos.elf ; python3 -m pytest -q -p no:cacheprovider test_os.py
video: build/ringos.elf ; python3 record.py build/ringos.mp4
iso: build/ringos.elf
	mkdir -p build/iso/boot/grub && cp $< build/iso/boot/ && printf 'set timeout=0\nmenuentry RingOS { multiboot /boot/ringos.elf }\n' > build/iso/boot/grub/grub.cfg
	grub-mkrescue -o build/ringos.iso build/iso
clean: ; rm -rf build
