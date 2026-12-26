"""Feature flags: what operators override of the flags the modules declare in code (FLAG-01 onward).

It implements the kernel's ``Flags`` port, so a module asks ``kernel.flags.is_on`` and never imports this one.
"""
