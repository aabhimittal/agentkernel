CFLAGS = -m32 -march=i386 -std=gnu11 -O2 -Wall -Wextra -Werror -ffreestanding -fno-pie -fno-stack-protector -fno-asynchronous-unwind-tables \
         -fcf-protection=none -mgeneral-regs-only
LD = ld -m elf_i386 --build-id=none --no-warn-rwx-segments
KERNEL = boot screen memory interrupts disk files process lib
PROGRAMS = shell ls cat top race racer agent crash count spin
QEMU = qemu-system-i386 -m 64 -no-reboot
FILES = $(PROGRAMS:%=build/bin/%) programs/notes

build/ringos.elf: $(KERNEL:%=build/%.o) kernel.ld
	$(LD) -T kernel.ld -o $@ $(KERNEL:%=build/%.o)
build/boot.o: boot.S build/fresh.img
	gcc $(CFLAGS) -Ibuild -Wa,-Ibuild -c $< -o $@
build/%.o: %.c kernel.h shared.h programs/ring.h
	@mkdir -p $(@D)
	gcc $(CFLAGS) -c $< -o $@
# a program is linked for the address it sees in user space, then saved as plain bytes
build/bin/%: build/programs/%.o build/programs/ring.o build/lib.o programs/programs.ld
	@mkdir -p $(@D)
	$(LD) -T programs/programs.ld -o build/programs/$*.elf $(filter %.o,$^)
	objcopy -O binary --set-section-flags .bss=alloc,load,contents build/programs/$*.elf $@
build/fresh.img: $(FILES) mkfs.py ; rm -f $@ && python3 mkfs.py $@ $(FILES)
# your disk: new programs are copied in, your own files stay, and "make clean" leaves it alone
disk.img: $(FILES) mkfs.py ; python3 mkfs.py $@ $(FILES)
DISK = -drive file=disk.img,format=raw,if=ide
.SECONDARY:

.PHONY: run terminal test iso video video-files clean
run: build/ringos.elf disk.img ; $(QEMU) -kernel $< $(DISK)
terminal: build/ringos.elf disk.img ; $(QEMU) -kernel $< $(DISK) -display none -serial mon:stdio
test: build/ringos.elf ; python3 -m pytest -q -p no:cacheprovider test_os.py
video: build/ringos.elf ; python3 record.py build/ringos.mp4
video-files: build/ringos.elf ; python3 record.py build/ringos-files.mp4
iso: build/ringos.elf
	mkdir -p build/iso/boot/grub && cp $< build/iso/boot/ && printf 'set timeout=0\nmenuentry RingOS { multiboot /boot/ringos.elf }\n' > build/iso/boot/grub/grub.cfg
	grub-mkrescue -o build/ringos.iso build/iso
clean: ; rm -rf build
