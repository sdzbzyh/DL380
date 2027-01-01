/*
 * BIOSDUMP.COM -- read-only 1 MiB system ROM dump for the DL380 G3.
 *
 * Runs on a plain DOS boot floppy (FreeDOS via iLO virtual floppy),
 * started by AUTOEXEC.BAT.  No Python, no third-party runtime on
 * the target: the program briefly switches the CPU into 32-bit
 * protected mode itself, copies 16 KiB chunks from the FWH window
 * at 0xFFF00000 into a conventional-memory buffer, switches back
 * to real mode and writes each chunk to BIOSDUMP.BIN via a plain
 * DOS handle write.
 *
 * SAFETY BY CONSTRUCTION: this program contains no flash-unlock
 * sequence and never writes anywhere in the ROM window; the only
 * accesses to 0xFFF00000..0xFFFFFFFF are reads (rep movsl with the
 * ROM as source).  A bug can hang the boot (reset to recover) but
 * cannot corrupt the flash.
 *
 * Build (analysis machine, GNU binutils):
 *   as --32 -o dosreader.o tools/dosreader.S
 *   ld -m elf_i386 -T tools/dosreader.ld -o biosdump.com dosreader.o
 * The .COM image starts with _start code (origin 0x100).
 */

	.code16
	.text
	.globl	_start
_start:
	movw	%cs, %ax
	movw	%ax, %ds
	movw	%ax, %es
	movw	%ax, load_seg

	/* edx = cs << 4  (physical load base) */
	xorl	%edx, %edx
	movw	%cs, %dx
	shll	$4, %edx
	movl	%edx, load_base

	/* Patch descriptor base fields of the four load-based
	 * entries (code32, code16, data16, data32load -- contiguous,
	 * 8 bytes each).  %di starts at the first base field; per
	 * entry we write base bits 0..15 at +0/+1, bits 16..23 at +2
	 * and the high base byte at +5 (descriptor byte 7).
	 * The code32 base MUST be the load base: the far jump target
	 * (pm_entry) is a PSP-segment-relative offset, and with a
	 * zero base the CPU would fetch from physical 0x18x instead
	 * of load_base+0x18x.  (Caught by emulation, would have
	 * crashed on hardware.) */
	leaw	gdt_code32_base, %di
	movw	$4, %cx
1:	movw	load_base, %ax
	movw	%ax, (%di)
	movb	load_base+2, %al
	movb	%al, 2(%di)
	movb	$0, 5(%di)
	addw	$8, %di
	decw	%cx
	jnz	1b

	/* gdt_ptr: limit = 6*8-1 = 47, base = load_base + gdt */
	movl	load_base, %eax
	xorl	%edx, %edx
	leaw	gdt, %bx
	movw	%bx, %dx
	addl	%edx, %eax
	movl	%eax, gdt_ptr+2
	movw	$47, gdt_ptr

	/* create BIOSDUMP.BIN */
	movb	$0x3C, %ah
	xorw	%cx, %cx
	leaw	filename, %dx
	int	$0x21
	jc	read_fail
	movw	%ax, handle

	movl	$0, offset_var

copy_loop:
	cmpl	$0x100000, offset_var
	jae	copy_done

	cli
	lgdt	gdt_ptr
	movl	%cr0, %eax
	orl	$1, %eax
	movl	%eax, %cr0
	.byte	0xEA			/* ljmp $0x08, $pm_entry */
	.word	pm_entry
	.word	0x08

	.code32
pm_entry:
	movw	$0x28, %ax		/* data32 flat (ROM source) */
	movw	%ax, %ds
	movw	$0x20, %ax		/* data32 load-based (dest) */
	movw	%ax, %es
	movl	%es:offset_var, %esi
	addl	$0xFFF00000, %esi
	leal	buffer, %edi
	movl	$0x1000, %ecx		/* 16 KiB / 4 */
	cld
	rep	movsl
	movw	$0x18, %ax		/* data16 load-based */
	movw	%ax, %ds
	movw	%ax, %es
	movw	%ax, %ss
	.byte	0x66, 0xEA		/* ljmp $0x10, $rm_return */
	.word	rm_return
	.word	0x10

	.code16
rm_return:
	/* Still in protected mode (16-bit code segment, data16
	 * selectors): grab the real-mode segment value first, then
	 * clear PE, and only then load segment registers with the
	 * real-mode value (loading DS with e.g. 0x1000 while PE is
	 * still set would raise #GP -- caught by emulation). */
	movw	load_seg, %ax
	movl	%cr0, %edx
	andl	$0xFFFFFFFE, %edx
	movl	%edx, %cr0
	movw	%ax, %ds
	movw	%ax, %es
	movw	%ax, %ss
	sti

	/* write chunk to file */
	movw	handle, %bx
	movw	$0x4000, %cx
	leaw	buffer, %dx
	movb	$0x40, %ah
	int	$0x21
	jc	read_fail
	cmpw	$0x4000, %ax
	jne	read_fail

	movb	$0x02, %ah		/* progress dot */
	movb	$'.', %dl
	int	$0x21

	addl	$0x4000, offset_var
	jmp	copy_loop

copy_done:
	movw	handle, %bx
	movb	$0x3E, %ah
	int	$0x21
	leaw	done_msg, %dx
	movb	$0x09, %ah
	int	$0x21
	movb	$0x4C, %ah
	xorb	%al, %al
	int	$0x21

read_fail:
	leaw	err_msg, %dx
	movb	$0x09, %ah
	int	$0x21
	movb	$0x4C, %ah
	movb	$1, %al
	int	$0x21

filename:	.asciz	"BIOSDUMP.BIN"
done_msg:	.asciz	"DONE: BIOSDUMP.BIN\r\n$"
err_msg:	.asciz	"ERROR\r\n$"

handle:		.word	0
load_seg:	.word	0
load_base:	.long	0
offset_var:	.long	0

gdt_ptr:	.word	0
		.long	0

	.align	4
gdt:
	.quad	0			/* null */
	.word	0xFFFF					/* code32 load (0x08) */
gdt_code32_base:
	.byte	0, 0, 0, 0x9A, 0xCF, 0
	.word	0xFFFF					/* code16 load (0x10) */
	.byte	0, 0, 0, 0x9A, 0x00, 0
	.word	0xFFFF					/* data16 load (0x18) */
	.byte	0, 0, 0, 0x92, 0x00, 0
	.word	0xFFFF					/* data32 load (0x20) */
	.byte	0, 0, 0, 0x92, 0xCF, 0
	.byte	0xFF, 0xFF, 0, 0, 0, 0x92, 0xCF, 0	/* data32 flat (0x28) */

buffer:	.space	0x4000
