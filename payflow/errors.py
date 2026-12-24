class DomainError(Exception):
    def __init__(self,status,reason):
        self.status=status
        self.reason=reason
        super().__init__(reason)
def conflict(reason):raise DomainError(409,reason)
def missing():raise DomainError(404,"not_found")
