def clean(s):
    s=s.replace('\r\n','\n')
    return s[:-1] if s.endswith('\n') else s
