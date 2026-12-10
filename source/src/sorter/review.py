"""A reviewed job owns original shooting-order indices, including non-adjacent ones."""
from dataclasses import dataclass


@dataclass(eq=False)
class Job:
    name: str
    members: list[int]
    custom_name: bool = False

    def label(self, photos):
        opening = photos[self.members[0]]
        return f"{self.name or 'Check opening photo'} · #{self.members[0]+1:03d} {opening.path.name} · {len(self.members)} photos"


class Review:
    def __init__(self, photos):
        self.jobs = []
        for i, photo in enumerate(photos):
            if not self.jobs or photo.start:
                self.jobs.append(Job(photo.name, []))
            self.jobs[-1].members.append(i)

    def move(self, source, target, indices):
        moving = set(indices)
        if (source is target or source not in self.jobs or target not in self.jobs
                or not moving or not moving.issubset(source.members)):
            raise ValueError("Select photos and a different destination job.")
        target.members = sorted([*target.members, *moving])
        source.members = [i for i in source.members if i not in moving]
        if not source.members:
            self.jobs.remove(source)

    def new_name_error(self, name):
        from sorter.workflow import export_folder_name
        if name.strip():
            key = export_folder_name(Job(name.strip(), [], True)).casefold()
            if any(job.name and export_folder_name(job).casefold() == key for job in self.jobs):
                return "A job with this folder name already exists. Choose another name."
        return ""

    def start_job(self, source, indices, name):
        name = name.strip()
        if not name or source not in self.jobs:
            raise ValueError("Choose a job and enter a name.")
        error = self.new_name_error(name)
        if error:
            raise ValueError(error)
        target = Job(name, [], custom_name=True)
        self.jobs.insert(self.jobs.index(source) + 1, target)
        try:
            self.move(source, target, indices)
        except ValueError:
            self.jobs.remove(target)
            raise
        return target

    def split(self, source, index, name):
        offset = source.members.index(index)
        if not offset:
            raise ValueError("Select a photo after the first photo in this job.")
        return self.start_job(source, source.members[offset:], name)

    def assignments(self, total):
        result = [None] * total
        for job in self.jobs:
            if not job.members:
                raise ValueError("Empty job in review.")
            for i in job.members:
                if not 0 <= i < total or result[i] is not None:
                    raise ValueError("A photo has an invalid or duplicate assignment.")
                result[i] = job
        if any(job is None for job in result):
            raise ValueError("Every photo must be assigned before export.")
        return result
